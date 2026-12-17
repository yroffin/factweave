"""The checks of the code_python profile on a SQLite project (spec: checks.md)."""

from datetime import UTC, datetime
from pathlib import Path

from fakes import FixedClock

from factweave.application.checks import ListAlerts, RunChecks
from factweave.application.facts import ProposeFacts
from factweave.application.locks import ProjectLocks
from factweave.domain.checks import Alert, AlertFilter
from factweave.domain.documents import (
    CodeLocation,
    DocumentFileName,
    Fragment,
    FragmentFilter,
    Importer,
)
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
NOW = datetime(2026, 12, 17, tzinfo=UTC)
APP = ProjectName("app")


class CodeProject:
    def __init__(self, root: Path) -> None:
        (root / "app" / "files").mkdir(parents=True)
        self.documents = SqliteDocumentStore(root)
        self.alerts = SqliteAlertStore(root)
        facts = SqliteFactStore(root)
        profiles = YamlProfileRepository(PROFILES)
        locks = ProjectLocks()
        self.propose = ProposeFacts(profiles, facts, FixedClock(), locks)
        self.run = RunChecks(
            profiles, facts, SqliteCheckRunner(root), self.alerts, FixedClock(), locks
        )
        document = self.documents.add(APP, DocumentFileName("app.zip"), NOW, Importer.CODE)
        self.documents.complete(
            APP,
            document.id,
            [
                Fragment(
                    i,
                    f"code {i}",
                    (path,),
                    (),
                    (),
                    CodeLocation("python", path, 10 * i + 1, 10 * i + 5),
                )
                for i, path in enumerate(["app/users.py", "app/orders.py", "app/handlers.py"])
            ],
            None,
        )
        stored = self.documents.fragments(APP, document.id, FragmentFilter(), 0, 10)
        self.fragments = [s.id for s in stored]

    def endpoint(self, key: str, method: str, route: str, fragment: int) -> list[ProposedFactLine]:
        return [
            ProposedFactLine(EntityRef(key=key), "method", method, fragment),
            ProposedFactLine(EntityRef(key=key), "route", route, fragment),
        ]

    def write(
        self,
        entities: list[tuple[str, str, str]],
        facts: list[ProposedFactLine],
        relations: list[tuple[str, str, str, int]] = [],  # noqa: B006
    ) -> None:
        self.propose.execute(
            APP,
            "code_python",
            Proposal(
                entities=tuple(ProposedEntity(*entity) for entity in entities),
                facts=tuple(facts),
                relations=tuple(
                    ProposedRelation(kind, EntityRef(key=s), EntityRef(key=t), fragment)
                    for kind, s, t, fragment in relations
                ),
            ),
        )

    def check(self, check_id: str) -> list[Alert]:
        self.run.execute(APP)
        return (
            ListAlerts(self.alerts).execute(APP, AlertFilter(None, check_id, False), 0, 50).alerts
        )


def handler(key: str, name: str, fragment: int) -> list[ProposedFactLine]:
    return [
        ProposedFactLine(EntityRef(key=key), "name", name, fragment),
        ProposedFactLine(EntityRef(key=key), "qualified_name", f"app.{name}", fragment),
        ProposedFactLine(EntityRef(key=key), "kind", "function", fragment),
    ]


def test_an_endpoint_without_handler_is_reported_with_its_file_and_lines(tmp_path: Path) -> None:
    project = CodeProject(tmp_path)
    users, orders, handlers = project.fragments
    project.write(
        [
            ("ep:create", "endpoint", "POST /users"),
            ("ep:list", "endpoint", "GET /orders"),
            ("fn:create", "function", "create_user"),
        ],
        project.endpoint("ep:create", "POST", "/users", users)
        + project.endpoint("ep:list", "GET", "/orders", orders)
        + handler("fn:create", "create_user", handlers),
        [("HANDLED_BY", "ep:create", "fn:create", users)],
    )

    [alert] = project.check("endpoint_without_handler")

    assert alert.severity.value == "warning"
    assert alert.message == "Endpoint GET /orders has no handler (app.zip app/orders.py:11-15)"
    assert {fact.code for fact in alert.facts} == {CodeLocation("python", "app/orders.py", 11, 15)}


def test_two_endpoints_with_the_same_route_are_reported(tmp_path: Path) -> None:
    project = CodeProject(tmp_path)
    users, orders, _ = project.fragments
    project.write(
        [
            ("ep:a", "endpoint", "POST /users (users.py)"),
            ("ep:b", "endpoint", "POST /users (orders.py)"),
            ("ep:c", "endpoint", "GET /users"),
        ],
        project.endpoint("ep:a", "POST", "/users", users)
        + project.endpoint("ep:b", "POST", "/users", orders)
        + project.endpoint("ep:c", "GET", "/users", users),
    )

    [alert] = project.check("duplicate_route")

    assert alert.severity.value == "error"
    assert alert.message == (
        "Route POST /users is declared by 2 endpoints: "
        "app.zip app/users.py:1-5, app.zip app/orders.py:11-15"
    )
    assert len(alert.facts) == 4
