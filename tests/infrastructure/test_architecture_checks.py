"""The checks of the architecture profile on a SQLite project (spec: checks.md)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes import FixedClock

from factweave.application.checks import ListAlerts, RunChecks
from factweave.application.facts import ProposeFacts
from factweave.application.locks import ProjectLocks
from factweave.domain.checks import Alert, AlertFilter
from factweave.domain.documents import DocumentFileName, Fragment, FragmentFilter
from factweave.domain.facts import (
    EntityRef,
    Proposal,
    ProposedEntity,
    ProposedFactLine,
    ProposedRelation,
)
from factweave.domain.projects import ProjectName
from factweave.infrastructure.sqlite_alerts import SqliteAlertStore
from factweave.infrastructure.sqlite_checks import SqliteCheckRunner
from factweave.infrastructure.sqlite_documents import SqliteDocumentStore
from factweave.infrastructure.sqlite_facts import SqliteFactStore
from factweave.infrastructure.yaml_profiles import YamlProfileRepository

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
NOW = datetime(2026, 12, 18, tzinfo=UTC)
ODYSSEE = ProjectName("odyssee")
type Line = tuple[str, str, object, int] | tuple[str, str, object, int, str]


class ArchitectureProject:
    """A project bound to `architecture`, written like over MCP, checked like checks_run."""

    def __init__(self, root: Path) -> None:
        (root / "odyssee" / "files").mkdir(parents=True)
        self.documents = SqliteDocumentStore(root)
        self.alerts = SqliteAlertStore(root)
        profiles = YamlProfileRepository(PROFILES)
        facts = SqliteFactStore(root)
        locks = ProjectLocks()
        self.propose = ProposeFacts(profiles, facts, FixedClock(), locks)
        self.run = RunChecks(
            profiles, facts, SqliteCheckRunner(root), self.alerts, FixedClock(), locks
        )
        self.ids: dict[str, int] = {}

    def document(self, name: str, kind: str | None = None, day: str | None = None) -> int:
        """The fragment of a one-page document, described by a source_document entity
        of that kind and date."""
        added = self.documents.add(ODYSSEE, DocumentFileName(name), NOW)
        self.documents.complete(
            ODYSSEE, added.id, [Fragment(0, f"{name} text", ("Section",), (1,), ())], "{}"
        )
        [fragment] = self.documents.fragments(ODYSSEE, added.id, FragmentFilter(), 0, 5)
        if kind is not None:
            key = f"doc:{name}"
            facts: list[Line] = [
                (key, "kind", kind, fragment.id),
                (key, "title", name, fragment.id),
            ]
            if day is not None:
                facts.append((key, "date", day, fragment.id))
            self.write([(key, "source_document", name)], facts)
        return fragment.id

    def write(
        self,
        entities: list[tuple[str, str, str]],
        facts: list[Line],
        relations: list[tuple[str, str, str, int]] = [],  # noqa: B006
    ) -> None:
        declared = {entity[0] for entity in entities}

        def ref(key: str) -> EntityRef:
            return EntityRef(key=key) if key in declared else EntityRef(entity_id=self.ids[key])

        result = self.propose.execute(
            ODYSSEE,
            "architecture",
            Proposal(
                entities=tuple(ProposedEntity(*entity) for entity in entities),
                facts=tuple(
                    ProposedFactLine(
                        ref(f[0]),
                        f[1],
                        f[2],  # type: ignore[arg-type]
                        f[3],
                        f[4] if len(f) > 4 else None,  # type: ignore[misc]
                    )
                    for f in facts
                ),
                relations=tuple(
                    ProposedRelation(kind, ref(s), ref(t), fragment)
                    for kind, s, t, fragment in relations
                ),
            ),
        )
        self.ids.update(result.entity_ids)

    def server(self, key: str, hostname: str, fragment: int, **attributes: object) -> None:
        self.write(
            [(key, "server", hostname)],
            [(key, "hostname", hostname, fragment)]
            + [(key, name, value, fragment) for name, value in attributes.items()],
        )

    def check(self, check_id: str | None) -> list[Alert]:
        self.run.execute(ODYSSEE)
        return (
            ListAlerts(self.alerts)
            .execute(ODYSSEE, AlertFilter(None, check_id, False), 0, 50)
            .alerts
        )

    def messages(self, check_id: str) -> list[str]:
        return [alert.message for alert in self.check(check_id)]


@pytest.fixture
def project(tmp_path: Path) -> ArchitectureProject:
    return ArchitectureProject(tmp_path)


# ---------------------------------------------------------------- server_attribute_mismatch


def test_two_documents_disagreeing_on_a_server_are_reported(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    cmdb = project.document("CMDB.xlsx", "CMDB_EXTRACT")
    project.server("a", "srv-odb-p01", dat, ram_gb=64, ip="10.20.1.11", os="RHEL")
    project.server("b", "SRV-ODB-P01 ", cmdb, ram_gb=32, ip="10.20.1.11", os="rhel")

    [alert] = project.check("server_attribute_mismatch")

    assert alert.severity.value == "warning"
    assert alert.message == "Server srv-odb-p01, ram_gb: 64 (DAT.docx p. 1) vs 32 (CMDB.xlsx p. 1)"
    assert len(alert.facts) == 2
    assert len(alert.entity_ids) == 2


def test_one_document_alone_raises_no_server_mismatch(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    project.server("a", "srv-odb-p01", dat, ram_gb=64)
    project.server("b", "srv-odb-p01", dat, ram_gb=32)
    assert project.check("server_attribute_mismatch") == []


# ------------------------------------------------------------ server_missing_from_inventory


def test_a_server_of_one_inventory_only_is_reported(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    cmdb = project.document("CMDB.xlsx", "CMDB_EXTRACT")
    project.server("a", "srv-web-p01", dat)
    project.server("b", "srv-web-p01", cmdb)
    project.server("c", "srv-odb-p02", dat)
    project.server("d", "srv-bkp-p01", cmdb)

    assert sorted(project.messages("server_missing_from_inventory")) == [
        "Server srv-bkp-p01 is in CMDB.xlsx (CMDB.xlsx p. 1) but in no DAT",
        "Server srv-odb-p02 is in DAT.docx (DAT.docx p. 1) but in no CMDB extract",
    ]


def test_no_inventory_check_without_both_kinds_of_document(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    other = project.document("notes.docx")
    project.server("a", "srv-odb-p02", dat)
    project.server("b", "srv-bkp-p01", other)
    assert project.check("server_missing_from_inventory") == []


# -------------------------------------------------------------------- stated_count_mismatch


def production(project: ArchitectureProject, fragment: int, count: int) -> None:
    project.write(
        [("env", "environment", "Production")],
        [
            ("env", "name", "Production", fragment),
            ("env", "kind", "production", fragment),
            ("env", "server_count", count, fragment),
            ("env", "network_range", "10.20.1.0/24", fragment),
        ],
    )


def test_a_stated_count_differing_from_the_described_servers(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    cmdb = project.document("CMDB.xlsx", "CMDB_EXTRACT")
    production(project, dat, 3)
    project.server("a", "srv-web-p01", dat, environment="production")
    project.server("b", "srv-app-p01", dat, environment="production")
    project.server("c", "srv-test-r01", dat, environment="test")
    project.server("d", "srv-odb-p01", cmdb, environment="production")

    [alert] = project.check("stated_count_mismatch")

    assert alert.message == (
        "Environment Production states 3 servers (DAT.docx p. 1) but DAT.docx describes 2: "
        "srv-app-p01, srv-web-p01"
    )


def test_a_count_matching_or_without_servers_is_not_reported(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    sla = project.document("SLA.pdf", "SLA")
    production(project, dat, 1)
    project.write(
        [("env2", "environment", "Production")],
        [
            ("env2", "name", "Production", sla),
            ("env2", "kind", "production", sla),
            ("env2", "server_count", 9, sla),
        ],
    )
    project.server("a", "srv-web-p01", dat, environment="production")
    project.write([], [], [("IN_ENVIRONMENT", "a", "env", dat)])
    assert project.check("stated_count_mismatch") == []


# ------------------------------------------------------------- ip_outside_environment_range


def test_an_ip_outside_the_range_of_its_environment(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    production(project, dat, 2)
    project.server("a", "srv-app-p01", dat, ip="10.20.10.51")
    project.server("b", "srv-web-p01", dat, ip="10.20.1.12", environment="production")
    project.server("c", "srv-odb-p01", dat, ip="not an ip", environment="production")
    project.write([], [], [("IN_ENVIRONMENT", "a", "env", dat)])

    [alert] = project.check("ip_outside_environment_range")

    assert alert.severity.value == "error"
    assert alert.message == (
        "Server srv-app-p01 has ip 10.20.10.51 (DAT.docx p. 1), outside Production "
        "10.20.1.0/24 (DAT.docx p. 1)"
    )


def test_no_range_check_with_an_invalid_range(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    project.write(
        [("env", "environment", "Recette")],
        [
            ("env", "name", "Recette", dat),
            ("env", "kind", "test", dat),
            ("env", "network_range", "10.20.10/33", dat),
        ],
    )
    project.server("a", "srv-app-r01", dat, ip="10.99.0.1", environment="test")
    assert project.check("ip_outside_environment_range") == []


# -------------------------------------------------------------------- flow_breaks_zone_rule


def dmz(project: ArchitectureProject, fragment: int) -> None:
    project.write(
        [("dmz", "network_zone", "DMZ")],
        [("dmz", "name", "DMZ", fragment), ("dmz", "allowed_targets", ["APP"], fragment)],
    )


def flow(project: ArchitectureProject, key: str, fragment: int, **attributes: object) -> None:
    project.write(
        [(key, "flow", key)],
        [(key, "description", f"Flow {key}", fragment)]
        + [(key, name, value, fragment) for name, value in attributes.items()],
    )


def test_a_flow_to_a_zone_its_source_may_not_reach(project: ArchitectureProject) -> None:
    matrix = project.document("flows.xlsx", "FLOW_MATRIX")
    dmz(project, matrix)
    flow(project, "f06", matrix, flow_id="F06", source_zone="DMZ", target_zone="DATA")
    flow(project, "f01", matrix, flow_id="F01", source_zone="dmz", target_zone="app")
    flow(project, "f02", matrix, flow_id="F02", source_zone="APP", target_zone="DATA")

    [alert] = project.check("flow_breaks_zone_rule")

    assert alert.severity.value == "error"
    assert alert.message == (
        "Flow F06 goes from DMZ to DATA (flows.xlsx p. 1); DMZ may only reach APP (flows.xlsx p. 1)"
    )
    assert len(alert.facts) == 3


def test_a_flow_within_one_zone_breaks_no_rule(project: ArchitectureProject) -> None:
    matrix = project.document("flows.xlsx", "FLOW_MATRIX")
    dmz(project, matrix)
    flow(project, "f09", matrix, source_zone="DMZ", target_zone="dmz")
    assert project.check("flow_breaks_zone_rule") == []


# ------------------------------------------------------------------------- unencrypted_flow


def test_an_active_flow_not_encrypted(project: ArchitectureProject) -> None:
    matrix = project.document("flows.xlsx", "FLOW_MATRIX")
    flow(project, "smtp", matrix, encrypted=False)
    flow(project, "f06", matrix, flow_id="F06", encrypted=False, status="active")
    flow(project, "old", matrix, encrypted=False, status="closed")
    flow(project, "new", matrix, encrypted=False, status="planned")
    flow(project, "tls", matrix, encrypted=True)

    assert sorted(project.messages("unencrypted_flow")) == [
        "Flow F06 is not encrypted (flows.xlsx p. 1)",
        "Flow Flow smtp is not encrypted (flows.xlsx p. 1)",
    ]


# ---------------------------------------------------------------- flow_without_matrix_entry


def test_a_dat_flow_with_no_matrix_entry(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    matrix = project.document("flows.xlsx", "FLOW_MATRIX")
    project.server("odb", "srv-odb-p01", dat)
    project.server("odb2", "SRV-ODB-P01", matrix)
    flow(project, "dat-db", dat, port=5432)
    flow(project, "mx-db", matrix, port=5432)
    project.write([], [], [("CONNECTS_TO", "dat-db", "odb", dat)])
    project.write([], [], [("CONNECTS_TO", "mx-db", "odb2", matrix)])
    flow(project, "dat-any", dat, port=5432)
    flow(project, "dat-linked", dat, port=8443)
    flow(project, "mx-linked", matrix, port=443)
    project.write([], [], [("SAME_FLOW_AS", "dat-linked", "mx-linked", dat)])
    flow(project, "f08", dat, port=443, target_name="api.partner.fr")
    flow(project, "mx-other", matrix, port=443, target_name="smtp.relay")

    [alert] = project.check("flow_without_matrix_entry")

    assert alert.severity.value == "info"
    assert alert.message == (
        "Flow Flow f08 (api.partner.fr:443, DAT.docx p. 1) has no entry in the flow matrix"
    )


def test_no_matrix_check_without_a_flow_matrix(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    flow(project, "f08", dat, port=443, target_name="api.partner.fr")
    assert project.check("flow_without_matrix_entry") == []


# ------------------------------------------------------------------- service_level_mismatch


def level(project: ArchitectureProject, key: str, fragment: int, kind: str, *value: object) -> None:
    attribute = "percent_value" if kind == "availability" else "duration_value"
    line: Line = (key, attribute, value[0], fragment, *value[1:])  # type: ignore[assignment]
    project.write([(key, "service_level", kind)], [(key, "kind", kind, fragment), line])


def test_service_levels_of_one_kind_disagreeing(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    sla = project.document("SLA.pdf", "SLA")
    level(project, "dat-rpo", dat, "rpo", 4, "hours")
    level(project, "sla-rpo", sla, "rpo", 60, "minutes")
    level(project, "dat-av", dat, "availability", 99.95)
    level(project, "sla-av", sla, "availability", 99.9)
    level(project, "dat-rto", dat, "rto", 4, "hours")
    level(project, "sla-rto", sla, "rto", 240, "minutes")

    assert sorted(project.messages("service_level_mismatch")) == [
        "Service level availability: 99.95 % (DAT.docx p. 1) vs 99.9 % (SLA.pdf p. 1)",
        "Service level rpo: 4 hours (DAT.docx p. 1) vs 60 minutes (SLA.pdf p. 1)",
    ]


def test_two_levels_of_a_kind_in_one_document_stay_apart_unless_linked(
    project: ArchitectureProject,
) -> None:
    dat = project.document("DAT.docx", "DAT")
    sla = project.document("SLA.pdf", "SLA")
    level(project, "full", dat, "backup_retention", 30, "days")
    level(project, "logs", dat, "backup_retention", 7, "days")
    level(project, "sla", sla, "backup_retention", 1, "months")
    assert project.check("service_level_mismatch") == []

    project.write([], [], [("SAME_SERVICE_LEVEL_AS", "sla", "full", sla)])
    assert project.messages("service_level_mismatch") == [
        "Service level backup_retention: 30 days (DAT.docx p. 1) vs 1 months (SLA.pdf p. 1)"
    ]


# ---------------------------------------------------------- decommissioned_still_in_service


def decommission(project: ArchitectureProject, fragment: int) -> None:
    project.write(
        [("d7", "decision", "D-07")],
        [
            ("d7", "code", "D-07", fragment),
            ("d7", "statement", "Decommission srv-batch-p01", fragment),
            ("d7", "action", "decommission", fragment),
            ("d7", "decided_on", "2026-09-15", fragment),
            ("d7", "due_date", "2026-11-30", fragment),
        ],
    )


def test_a_server_still_in_service_after_its_decommission(project: ArchitectureProject) -> None:
    minutes = project.document("COPIL.docx", "MINUTES", "2026-09-15")
    old = project.document("DAT.docx", "DAT", "2026-06-01")
    cmdb = project.document("CMDB.xlsx", "CMDB_EXTRACT", "2026-12-05")
    decommission(project, minutes)
    project.server("m", "srv-batch-p01", minutes)
    project.server("a", "srv-batch-p01", old, status="in_service")
    project.server("b", "srv-batch-p01", cmdb, status="in_service")
    flow(project, "f04", cmdb, flow_id="F04", status="active")
    project.write(
        [],
        [],
        [("CONCERNS_SERVER", "d7", "m", minutes), ("CONNECTS_FROM", "f04", "b", cmdb)],
    )

    assert sorted(project.messages("decommissioned_still_in_service")) == [
        "Decision D-07 decommissions srv-batch-p01 on 2026-11-30 (COPIL.docx p. 1), but "
        "CMDB.xlsx of 2026-12-05 still shows flow F04 active (CMDB.xlsx p. 1)",
        "Decision D-07 decommissions srv-batch-p01 on 2026-11-30 (COPIL.docx p. 1), but "
        "CMDB.xlsx of 2026-12-05 still shows it in service (CMDB.xlsx p. 1)",
    ]


def test_no_decommission_alert_without_a_later_document(project: ArchitectureProject) -> None:
    minutes = project.document("COPIL.docx", "MINUTES", "2026-09-15")
    cmdb = project.document("CMDB.xlsx", "CMDB_EXTRACT")
    decommission(project, minutes)
    project.server("m", "srv-batch-p01", minutes)
    project.server("b", "srv-batch-p01", cmdb, status="in_service")
    project.write([], [], [("CONCERNS_SERVER", "d7", "m", minutes)])
    assert project.check("decommissioned_still_in_service") == []


# ------------------------------------------------------------------------- end_of_life_os


def test_a_server_running_an_end_of_life_os(project: ArchitectureProject) -> None:
    cmdb = project.document("CMDB.xlsx", "CMDB_EXTRACT", "2026-12-05")
    old = project.document("DAT-2023.docx", "DAT", "2023-01-10")
    project.server("r01", "srv-odb-r01", cmdb, os="CentOS", os_version="7.9")
    project.server("p01", "srv-odb-p01", cmdb, os="RHEL", os_version="9.4")
    project.server("u", "srv-old", old, os="Ubuntu 20.04 LTS")
    project.server("w", "srv-win", cmdb, os="Windows Server 2012 R2")

    [centos, windows] = project.check("end_of_life_os")

    assert centos.severity.value == "warning"
    assert centos.message == (
        "Server srv-odb-r01 runs CentOS 7.9, end of life since 2024-06-30 (CMDB.xlsx p. 1)"
    )
    assert len(centos.facts) == 2
    assert windows.message == (
        "Server srv-win runs Windows Server 2012 R2, end of life since 2023-10-10 (CMDB.xlsx p. 1)"
    )


def test_an_os_without_document_date_is_compared_with_the_run_date(
    project: ArchitectureProject,
) -> None:
    dat = project.document("DAT.docx", "DAT")
    project.server("a", "srv-a", dat, os="Debian", os_version="12")
    project.server("b", "srv-b", dat, os="Debian GNU/Linux", os_version="10")
    assert project.messages("end_of_life_os") == [
        "Server srv-b runs Debian GNU/Linux 10, end of life since 2024-06-30 (DAT.docx p. 1)"
    ]


# ------------------------------------------------------------------------------- the profile


def test_two_runs_give_the_same_alerts(project: ArchitectureProject) -> None:
    dat = project.document("DAT.docx", "DAT")
    cmdb = project.document("CMDB.xlsx", "CMDB_EXTRACT")
    project.server("a", "srv-odb-p01", dat, ram_gb=64, os="CentOS", os_version="7")
    project.server("c", "srv-odb-p02", dat)
    project.server("b", "srv-odb-p01", cmdb, ram_gb=32)
    first = project.check(None)
    second = project.check(None)
    assert [(a.id, a.message) for a in first] == [(a.id, a.message) for a in second]
    assert len(first) == 3


# ------------------------------------------------------------------------------- ODYSSEE


def odyssee(project: ArchitectureProject) -> None:
    """The fictional ODYSSEE file as an extraction following the v4 method writes it,
    reduced to what the planted inconsistencies and positive controls need."""
    dat = project.document("DAT_ODYSSEE_v1.3.docx", "DAT", "2026-09-02")
    cmdb = project.document("Inventaire_CMDB_ODYSSEE_2026-12-05.pdf", "CMDB_EXTRACT", "2026-12-05")
    matrix = project.document("Matrice_flux_ODYSSEE_2026-11-20.xlsx", "FLOW_MATRIX", "2026-11-20")
    minutes = project.document("CR_COPIL_ODYSSEE_2026-10-14.md", "MINUTES", "2026-10-14")
    sla = project.document("Annexe3_SLA_Altiplan_ODYSSEE.pdf", "SLA", "2026-03-28")
    project.write(
        [("prod", "environment", "Production"), ("rec", "environment", "Recette")],
        [
            ("prod", "name", "Production", dat),
            ("prod", "kind", "production", dat),
            ("prod", "network_range", "10.20.0.0/16", dat),
            ("prod", "server_count", 6, dat),
            ("rec", "name", "Recette", dat),
            ("rec", "kind", "test", dat),
            ("rec", "network_range", "10.40.0.0/16", dat),
            ("rec", "server_count", 2, dat),
        ],
    )
    dat_servers = {
        "srv-web-p01": "10.20.0.11",
        "srv-web-p02": "10.20.0.12",
        "srv-app-p01": "10.20.10.21",
        "srv-app-p02": "10.20.10.22",
        "srv-odb-p01": "10.20.20.31",
        "srv-odb-p02": "10.20.20.32",
        "srv-batch-p01": "10.20.10.41",
    }
    for hostname, ip in dat_servers.items():
        ram = {"ram_gb": 64} if hostname == "srv-odb-p01" else {}
        project.server(f"dat:{hostname}", hostname, dat, ip=ip, environment="production", **ram)
        project.write([], [], [("IN_ENVIRONMENT", f"dat:{hostname}", "prod", dat)])
    for hostname, ip in dat_servers.items():
        if hostname == "srv-odb-p02":
            continue
        extra: dict[str, object] = {"status": "in_service"}
        if hostname == "srv-odb-p01":
            extra["ram_gb"] = 32
        project.server(f"cmdb:{hostname}", hostname, cmdb, ip=ip, environment="production", **extra)
    project.server("cmdb:srv-web-p03", "srv-web-p03", cmdb, ip="10.20.0.13")
    project.server("cmdb:srv-bkp-p01", "srv-bkp-p01", cmdb, ip="10.20.20.50")
    project.server("cmdb:srv-app-r01", "srv-app-r01", cmdb, ip="10.20.10.51", environment="test")
    project.server(
        "cmdb:srv-odb-r01",
        "srv-odb-r01",
        cmdb,
        ip="10.40.20.31",
        environment="test",
        os="CentOS",
        os_version="7.9",
    )
    project.write(
        [("dmz", "network_zone", "DMZ")],
        [("dmz", "name", "DMZ", dat), ("dmz", "allowed_targets", ["APP"], dat)],
    )
    flow(
        project,
        "smtp",
        dat,
        target_name="smtp-relay.valmorin.local",
        port=587,
        protocol="SMTP",
        encrypted=True,
    )
    flow(project, "f01", matrix, flow_id="F01", source_zone="DMZ", target_zone="APP", port=443)
    flow(
        project,
        "f06",
        matrix,
        flow_id="F06",
        source_zone="DMZ",
        target_zone="DATA",
        port=5432,
        encrypted=False,
        status="active",
    )
    flow(project, "f08", matrix, flow_id="F08", port=80, encrypted=False, status="active")
    level(project, "dat-av", dat, "availability", 99.95)
    level(project, "sla-av", sla, "availability", 99.9)
    level(project, "dat-rto", dat, "rto", 4, "hours")
    level(project, "sla-rto", sla, "rto", 4, "hours")
    level(project, "dat-rpo", dat, "rpo", 4, "hours")
    level(project, "sla-rpo", sla, "rpo", 1, "hours")
    project.write(
        [("d3", "decision", "D3")],
        [
            ("d3", "code", "D3", minutes),
            ("d3", "statement", "Décommissionner srv-batch-p01", minutes),
            ("d3", "action", "decommission", minutes),
            ("d3", "due_date", "2026-11-30", minutes),
        ],
        [("CONCERNS_SERVER", "d3", "dat:srv-batch-p01", minutes)],
    )


def test_odyssee_raises_the_planted_inconsistencies(project: ArchitectureProject) -> None:
    odyssee(project)
    project.run.execute(ODYSSEE)
    alerts = {
        (a.check_id, a.message)
        for a in ListAlerts(project.alerts).execute(ODYSSEE, AlertFilter(), 0, 50).alerts
    }
    dat, cmdb = "DAT_ODYSSEE_v1.3.docx p. 1", "Inventaire_CMDB_ODYSSEE_2026-12-05.pdf p. 1"
    matrix, sla = (
        "Matrice_flux_ODYSSEE_2026-11-20.xlsx p. 1",
        "Annexe3_SLA_Altiplan_ODYSSEE.pdf p. 1",
    )
    expected = {
        (  # I1
            "server_missing_from_inventory",
            f"Server srv-odb-p02 is in DAT_ODYSSEE_v1.3.docx ({dat}) but in no CMDB extract",
        ),
        (  # I2
            "server_missing_from_inventory",
            "Server srv-web-p03 is in Inventaire_CMDB_ODYSSEE_2026-12-05.pdf "
            f"({cmdb}) but in no DAT",
        ),
        ("server_attribute_mismatch", f"Server srv-odb-p01, ram_gb: 64 ({dat}) vs 32 ({cmdb})"),
        (  # I5
            "flow_breaks_zone_rule",
            f"Flow F06 goes from DMZ to DATA ({matrix}); DMZ may only reach APP ({dat})",
        ),
        (  # I6
            "flow_without_matrix_entry",
            f"Flow Flow smtp (smtp-relay.valmorin.local:587, {dat}) has no entry in the flow "
            "matrix",
        ),
        ("service_level_mismatch", f"Service level rpo: 4 hours ({dat}) vs 1 hours ({sla})"),
        (  # I8
            "service_level_mismatch",
            f"Service level availability: 99.95 % ({dat}) vs 99.9 % ({sla})",
        ),
        (  # I9
            "stated_count_mismatch",
            f"Environment Production states 6 servers ({dat}) but DAT_ODYSSEE_v1.3.docx "
            "describes 7: srv-app-p01, srv-app-p02, srv-batch-p01, srv-odb-p01, srv-odb-p02, "
            "srv-web-p01, srv-web-p02",
        ),
        (  # I10
            "ip_outside_environment_range",
            f"Server srv-app-r01 has ip 10.20.10.51 ({cmdb}), outside Recette 10.40.0.0/16 ({dat})",
        ),
        (  # I11
            "decommissioned_still_in_service",
            "Decision D3 decommissions srv-batch-p01 on 2026-11-30 "
            "(CR_COPIL_ODYSSEE_2026-10-14.md p. 1), but Inventaire_CMDB_ODYSSEE_2026-12-05.pdf "
            f"of 2026-12-05 still shows it in service ({cmdb})",
        ),
        ("unencrypted_flow", f"Flow F08 is not encrypted ({matrix})"),  # I14
        (  # I16
            "end_of_life_os",
            f"Server srv-odb-r01 runs CentOS 7.9, end of life since 2024-06-30 ({cmdb})",
        ),
        # Expected extras, not bugs.
        (
            "server_missing_from_inventory",
            "Server srv-bkp-p01 is in Inventaire_CMDB_ODYSSEE_2026-12-05.pdf "
            f"({cmdb}) but in no DAT",
        ),
        ("unencrypted_flow", f"Flow F06 is not encrypted ({matrix})"),
    }
    assert expected <= alerts
    # Positive controls: RTO is 4 h everywhere, production ips agree.
    assert not any(m.startswith("Service level rto") for _, m in alerts)
    assert not any(", ip:" in m for c, m in alerts if c == "server_attribute_mismatch")
