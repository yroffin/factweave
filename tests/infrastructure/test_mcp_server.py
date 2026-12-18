"""The MCP tools, called by a real MCP client over HTTP on the app built by main."""

import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import httpx2
import pytest
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client
from nicegui.testing.general import nicegui_reset_globals

from factweave.application.locks import ProjectLocks
from factweave.application.reading import MAX_TEXT_PER_READ
from factweave.application.review import ReviewFact
from factweave.domain.documents import (
    ArchiveCounts,
    CodeLocation,
    DocumentFileName,
    Fragment,
    FragmentFilter,
    Importer,
)
from factweave.domain.facts import ProfileBinding
from factweave.domain.projects import ProjectName
from factweave.domain.review import ReviewDecision
from factweave.infrastructure.mcp_server import EntityTypeOut
from factweave.infrastructure.sqlite_documents import SqliteDocumentStore
from factweave.infrastructure.sqlite_facts import SqliteFactStore
from factweave.main import build_app

pytestmark = pytest.mark.anyio

BASE_URL = "http://localhost:9000"
DEMO = ProjectName("demo")
PROFILES = Path(__file__).resolve().parents[2] / "profiles"
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@dataclass
class McpWorld:
    root: Path
    http: httpx2.AsyncClient
    store: SqliteDocumentStore

    def project(self, name: str) -> None:
        (self.root / name / "files").mkdir(parents=True, exist_ok=True)

    def bind(self, name: str, profile: str, version: int) -> None:
        """Bind a project to a profile, as the UI does at creation."""
        SqliteFactStore(self.root).bind_profile(ProjectName(name), ProfileBinding(profile, version))

    def document(self, name: str, fragments: list[Fragment] | None = None) -> int:
        document = self.store.add(DEMO, DocumentFileName(name), NOW)
        if fragments is not None:
            self.store.complete(DEMO, document.id, fragments, "{}")
        return document.id

    async def call(self, tool: str, **arguments: Any) -> Any:  # noqa: ANN401
        """Structured result of a tool; lists come wrapped in `result`."""
        async with Client(streamable_http_client(f"{BASE_URL}/mcp", http_client=self.http)) as c:
            result = await c.call_tool(tool, arguments)
        assert not result.is_error, result.content
        content = result.structured_content
        return content["result"] if set(content) == {"result"} else content

    async def error(self, tool: str, **arguments: Any) -> str:  # noqa: ANN401
        async with Client(streamable_http_client(f"{BASE_URL}/mcp", http_client=self.http)) as c:
            result = await c.call_tool(tool, arguments)
        assert result.is_error
        return " ".join(getattr(block, "text", "") for block in result.content)


@pytest.fixture
async def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[McpWorld]:
    monkeypatch.chdir(tmp_path)  # no .env from the repository
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("PROFILES_DIR", str(PROFILES))
    with nicegui_reset_globals():  # NiceGUI's app is global: UI tests may have started it
        app = build_app()
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=BASE_URL) as http,
        ):
            yield McpWorld(tmp_path / "projects", http, SqliteDocumentStore(tmp_path / "projects"))


def fragments(count: int) -> list[Fragment]:
    return [
        Fragment(i, f"Article\ntext {i}", ("Article",), (i // 10 + 1,), ()) for i in range(count)
    ]


async def test_lists_the_tools_only_facts_propose_and_checks_run_write(world: McpWorld) -> None:
    async with Client(streamable_http_client(f"{BASE_URL}/mcp/", http_client=world.http)) as c:
        tools = (await c.list_tools()).tools
    assert sorted(t.name for t in tools) == [
        "alerts_list",
        "checks_run",
        "document_outline",
        "documents_list",
        "facts_list",
        "facts_propose",
        "fragments_get",
        "fragments_read",
        "fragments_search",
        "graph_query",
        "graph_schema",
        "profile_read",
        "profiles_list",
        "projects_list",
    ]
    readers = [t for t in tools if t.name not in ("facts_propose", "checks_run")]
    assert all(t.annotations and t.annotations.read_only_hint for t in readers)
    writer = next(t for t in tools if t.name == "facts_propose").annotations
    assert writer is not None
    assert (writer.read_only_hint, writer.destructive_hint, writer.idempotent_hint) == (
        False,
        False,
        False,
    )
    checks = next(t for t in tools if t.name == "checks_run").annotations
    assert checks is not None
    assert (checks.read_only_hint, checks.destructive_hint, checks.idempotent_hint) == (
        False,
        False,
        True,
    )


async def test_other_hosts_are_refused(world: McpWorld) -> None:
    response = await world.http.post(
        "/mcp/",
        headers={
            "Host": "core:9000",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        content=b"{}",
    )
    assert response.status_code == 421


async def test_subscriptions_listen_is_refused(world: McpWorld) -> None:
    # A listen stream stays open until the client leaves: uvicorn would wait for it on
    # shutdown and on every --reload.
    with anyio.fail_after(5):
        async with Client(streamable_http_client(f"{BASE_URL}/mcp", http_client=world.http)) as c:
            assert c.protocol_version == "2026-07-28"
            with pytest.raises(MCPError, match="Method not found"):
                async with c.listen(tools_list_changed=True):
                    pass


async def test_projects_list(world: McpWorld) -> None:
    assert await world.call("projects_list") == []
    world.project("tender-b")
    world.project("demo")
    world.bind("tender-b", "tender", 4)
    assert await world.call("projects_list") == [
        {"name": "demo", "profile": None, "profile_version": None},
        {"name": "tender-b", "profile": "tender", "profile_version": 4},
    ]


@pytest.mark.parametrize(
    "tool",
    ["documents_list", "document_outline", "fragments_read", "fragments_search", "fragments_get"],
)
@pytest.mark.parametrize("name", ["missing", "Not valid"])
async def test_unknown_or_invalid_project(world: McpWorld, tool: str, name: str) -> None:
    assert f"Project {name} not found" in await world.error(
        tool, project=name, document_id=1, query="x", fragment_ids=[1]
    )


async def test_documents_list(world: McpWorld) -> None:
    world.project("demo")
    assert await world.call("documents_list", project="demo") == []
    assert not (world.root / "demo" / "db.sqlite").exists()

    first = world.document("rc.pdf", fragments(12))
    failed = world.document("broken.pdf")
    world.store.fail(DEMO, failed, "Bad PDF")
    world.document("cctp.docx")
    assert await world.call("documents_list", project="demo") == [
        {
            "id": first,
            "file_name": "rc.pdf",
            "status": "imported",
            "importer": "docling",
            "fragment_count": 12,
            "page_count": 2,
            "file_count": None,
            "error_count": None,
            "skipped_count": None,
            "error": None,
        },
        {
            "id": failed,
            "file_name": "broken.pdf",
            "status": "failed",
            "importer": "docling",
            "fragment_count": 0,
            "page_count": 0,
            "file_count": None,
            "error_count": None,
            "skipped_count": None,
            "error": "Bad PDF",
        },
        {
            "id": failed + 1,
            "file_name": "cctp.docx",
            "status": "importing",
            "importer": "docling",
            "fragment_count": 0,
            "page_count": 0,
            "file_count": None,
            "error_count": None,
            "skipped_count": None,
            "error": None,
        },
    ]


async def test_document_outline(world: McpWorld) -> None:
    world.project("demo")
    document_id = world.document(
        "rc.pdf",
        [
            Fragment(0, "intro", (), (1,), ()),
            Fragment(1, "a", ("Règlement",), (1,), ()),
            Fragment(2, "b", ("Règlement", "Article 2"), (2,), ()),
            Fragment(3, "c", ("Règlement", "Article 2"), (3,), ()),
            Fragment(4, "d", ("Annexe",), (), ()),
        ],
    )
    entries = [
        {"headings": ["Règlement"], "first_page": 1, "fragment_count": 1},
        {"headings": ["Règlement", "Article 2"], "first_page": 2, "fragment_count": 2},
        {"headings": ["Annexe"], "first_page": None, "fragment_count": 1},
    ]
    assert await world.call("document_outline", project="demo", document_id=document_id) == {
        "entries": entries,
        "total": 3,
        "next_offset": None,
    }
    first = await world.call(
        "document_outline", project="demo", document_id=document_id, offset=0, limit=2
    )
    assert (first["entries"], first["total"], first["next_offset"]) == (entries[:2], 3, 2)
    rest = await world.call(
        "document_outline", project="demo", document_id=document_id, offset=2, limit=2
    )
    assert (rest["entries"], rest["next_offset"]) == (entries[2:], None)
    assert "limit: must be between 1 and 500, got 501" in await world.error(
        "document_outline", project="demo", document_id=document_id, limit=501
    )
    importing = world.document("cctp.pdf")
    assert await world.call("document_outline", project="demo", document_id=importing) == {
        "entries": [],
        "total": 0,
        "next_offset": None,
    }


async def test_fragments_read_pages_through_the_document(world: McpWorld) -> None:
    world.project("demo")
    document_id = world.document("rc.pdf", fragments(45))
    first = await world.call("fragments_read", project="demo", document_id=document_id)
    assert (len(first["fragments"]), first["total"], first["next_offset"]) == (20, 45, 20)
    assert set(first["fragments"][0]) == {
        "fragment_id",
        "position",
        "headings",
        "pages",
        "language",
        "path",
        "line_start",
        "line_end",
        "text",
        "truncated",
    }
    positions: list[int] = []
    offset: int | None = 0
    while offset is not None:
        page = await world.call(
            "fragments_read", project="demo", document_id=document_id, offset=offset
        )
        positions += [f["position"] for f in page["fragments"]]
        offset = page["next_offset"]
    assert positions == list(range(45))


async def test_fragments_read_filters(world: McpWorld) -> None:
    world.project("demo")
    document_id = world.document(
        "rc.pdf",
        [
            Fragment(0, "a", ("Règlement",), (1,), ()),
            Fragment(1, "b", ("Règlement", "Article 2"), (2,), ()),
            Fragment(2, "c", ("Annexe",), (2,), ()),
        ],
    )

    async def positions(**filters: Any) -> list[int]:  # noqa: ANN401
        page = await world.call(
            "fragments_read", project="demo", document_id=document_id, **filters
        )
        return [f["position"] for f in page["fragments"]]

    assert await positions(page=2) == [1, 2]
    assert await positions(section="Règlement") == [0, 1]
    assert await positions(page=2, section="Règlement") == [1]


async def test_fragments_read_text_cap(world: McpWorld) -> None:
    world.project("demo")
    long_text = "x" * (MAX_TEXT_PER_READ + 1)
    document_id = world.document(
        "rc.pdf", [Fragment(0, long_text, (), (), ()), Fragment(1, "short", (), (), ())]
    )
    page = await world.call("fragments_read", project="demo", document_id=document_id)
    assert len(page["fragments"]) == 1
    assert page["fragments"][0]["truncated"] is True
    assert len(page["fragments"][0]["text"]) == MAX_TEXT_PER_READ
    assert page["next_offset"] == 1


async def test_fragments_read_errors(world: McpWorld) -> None:
    world.project("demo")
    document_id = world.document("rc.pdf", fragments(1))
    assert "Document 99 not found" in await world.error(
        "fragments_read", project="demo", document_id=99
    )
    assert "Document 99 not found" in await world.error(
        "document_outline", project="demo", document_id=99
    )
    for arguments, argument in [
        ({"limit": 51}, "limit"),
        ({"limit": 0}, "limit"),
        ({"offset": -1}, "offset"),
    ]:
        message = await world.error(
            "fragments_read", project="demo", document_id=document_id, **arguments
        )
        assert f"{argument}:" in message


async def test_fragments_read_on_a_document_not_imported(world: McpWorld) -> None:
    world.project("demo")
    document_id = world.document("rc.pdf")
    page = await world.call("fragments_read", project="demo", document_id=document_id)
    assert page == {"fragments": [], "total": 0, "next_offset": None}


async def test_the_ui_still_answers_with_mcp_mounted(world: McpWorld) -> None:
    world.project("demo")
    assert (await world.http.get("/")).status_code == 200
    assert (await world.http.get("/projects/demo")).status_code == 200


async def test_profiles_list(world: McpWorld) -> None:
    architecture, code_python, tender = await world.call("profiles_list")
    assert architecture["name"] == "architecture"
    assert code_python["name"] == "code_python"
    assert tender["name"] == "tender"
    assert tender["description"].startswith("French public procurement files")


async def test_profile_read(world: McpWorld) -> None:
    profile = await world.call("profile_read", name="tender")
    assert profile["name"] == "tender"
    assert next(iter(profile)) == "method"
    assert len(profile["method"]) == 13
    assert len(profile["entity_types"]) == 17
    assert len(profile["relation_types"]) == 19
    assert profile["vocabularies"]["tax_basis"] == ["HT", "TTC", "NET_OF_VAT", "NOT_STATED"]
    consultation = next(e for e in profile["entity_types"] if e["name"] == "consultation")
    assert {
        "name": "procedure",
        "type": "enum",
        "required": False,
        "vocab": "procedure",
    } in consultation["attributes"]
    assert consultation["icon"] == "campaign"
    issue = next(e for e in profile["entity_types"] if e["name"] == "issue")
    assert {
        "name": "evidence",
        "type": "text",
        "required": False,
        "vocab": None,
        "many": True,
    } in issue["attributes"]
    assert all(
        "many" not in attribute
        for entity in profile["entity_types"]
        for attribute in entity["attributes"]
        if attribute["name"] != "evidence"
    )
    assert {"name": "HAS_LOT", "sources": ["consultation"], "target": "lot"} in profile[
        "relation_types"
    ]
    assert profile["checks"][0] == {
        "id": "weights_sum_to_100",
        "description": "Top-level criterion weights must sum to 100 %.",
    }


def test_profile_read_shows_an_icon_only_when_the_profile_names_one() -> None:
    assert "icon" not in EntityTypeOut(name="lot", description=None, attributes=[]).model_dump()
    with_icon = EntityTypeOut(name="lot", description=None, attributes=[], icon="gavel")
    assert with_icon.model_dump()["icon"] == "gavel"


async def test_profile_read_unknown(world: McpWorld) -> None:
    assert "Profile nope not found" in await world.error("profile_read", name="nope")


async def test_profile_read_of_a_project(world: McpWorld) -> None:
    world.project("odyssee")
    world.bind("odyssee", "architecture", 1)
    profile = await world.call("profile_read", project="odyssee")
    assert (profile["name"], profile["version"]) == ("architecture", 4)  # the loaded one
    assert len(profile["entity_types"]) == 11
    assert len(profile["relation_types"]) == 30
    relations = {r["name"]: r for r in profile["relation_types"]}
    assert relations["CONCERNS_SERVER"] == {
        "name": "CONCERNS_SERVER",
        "sources": ["decision", "issue"],
        "target": "server",
    }
    assert relations["SAME_SERVER_AS"]["sources"] == ["server"]


async def test_profile_read_needs_exactly_one_of_name_and_project(world: McpWorld) -> None:
    world.project("demo")
    expected = "Give exactly one of name and project"
    assert expected in await world.error("profile_read")
    assert expected in await world.error("profile_read", name="tender", project="demo")


async def test_profile_read_of_an_unbound_or_unknown_project(world: McpWorld) -> None:
    world.project("demo")
    assert "Project demo has no profile: choose one in the UI or pass profile" in (
        await world.error("profile_read", project="demo")
    )
    assert "Project missing not found" in await world.error("profile_read", project="missing")


async def test_fragments_search(world: McpWorld) -> None:
    world.project("demo")
    rc = world.document(
        "rc.pdf",
        [
            Fragment(0, "Règlement\nLe délai de remise", ("Règlement",), (2,), ()),
            Fragment(1, "Autre chose", (), (3,), ()),
        ],
    )
    cctp = world.document("cctp.pdf", [Fragment(0, "Les délais", (), (), ())])
    page = await world.call("fragments_search", project="demo", query="DELAI*")
    assert page["total"] == 2
    assert page["next_offset"] is None
    first = next(hit for hit in page["hits"] if hit["document_id"] == rc)
    assert first == {
        "fragment_id": first["fragment_id"],
        "document_id": rc,
        "file_name": "rc.pdf",
        "position": 0,
        "headings": ["Règlement"],
        "pages": [2],
        "language": None,
        "path": None,
        "line_start": None,
        "line_end": None,
        "snippet": "Règlement Le [délai] de remise",
    }
    assert {hit["document_id"] for hit in page["hits"]} == {rc, cctp}
    only = await world.call("fragments_search", project="demo", query="délais", document_id=cctp)
    assert [hit["document_id"] for hit in only["hits"]] == [cctp]
    paged = await world.call("fragments_search", project="demo", query="délai*", limit=1)
    assert (len(paged["hits"]), paged["total"], paged["next_offset"]) == (1, 2, 1)


async def test_fragments_search_errors(world: McpWorld) -> None:
    world.project("demo")
    world.document("rc.pdf", fragments(1))
    for arguments, message in [
        ({"query": '"'}, "query: no word to search"),
        ({"query": "( -"}, "query: no word to search"),
        ({"query": "x", "document_id": 99}, "Document 99 not found"),
        ({"query": "x", "limit": 51}, "limit: must be between 1 and 50, got 51"),
        ({"query": "x", "offset": -1}, "offset: must be 0 or more, got -1"),
    ]:
        assert message in await world.error("fragments_search", project="demo", **arguments)
    for query in ["NEAR(", "a:b", "-x"]:  # words, never an FTS5 syntax error
        page = await world.call("fragments_search", project="demo", query=query)
        assert page["total"] == 0


async def test_fragments_get(world: McpWorld) -> None:
    world.project("demo")
    document_id = world.document("rc.pdf", fragments(3))
    ids = [
        f["fragment_id"]
        for f in (await world.call("fragments_read", project="demo", document_id=document_id))[
            "fragments"
        ]
    ]
    result = await world.call("fragments_get", project="demo", fragment_ids=[ids[2], ids[0]])
    assert [f["position"] for f in result["fragments"]] == [2, 0]
    assert result["fragments"][0] == {
        "fragment_id": ids[2],
        "position": 2,
        "headings": ["Article"],
        "pages": [1],
        "language": None,
        "path": None,
        "line_start": None,
        "line_end": None,
        "text": "Article\ntext 2",
        "truncated": False,
    }
    assert result["remaining_ids"] == []


async def test_fragments_get_errors(world: McpWorld) -> None:
    world.project("demo")
    world.document("rc.pdf", fragments(1))
    assert "Fragment 99 not found" in await world.error(
        "fragments_get", project="demo", fragment_ids=[1, 99]
    )
    assert "fragment_ids: must hold 1 to 20 ids, got 21" in await world.error(
        "fragments_get", project="demo", fragment_ids=list(range(1, 22))
    )


def vigy(cited: list[int]) -> dict[str, Any]:
    """The Vigy consultation and its submission deadline, citing two fragments."""
    return {
        "entities": [
            {"key": "cons", "type": "consultation", "label": "Vigy"},
            {"key": "deadline", "type": "milestone", "label": "Submission deadline"},
        ],
        "facts": [
            {"entity": "cons", "attribute": "buyer", "value": "Commune de Vigy",
             "fragment_id": cited[0]},
            {"entity": "cons", "attribute": "title", "value": "Maîtrise d'oeuvre",
             "fragment_id": cited[0]},
            {"entity": "cons", "attribute": "reference", "value": "2025-MOE-01",
             "fragment_id": cited[0], "raw_text": "Référence : 2025-MOE-01"},
            {"entity": "cons", "attribute": "procedure", "value": "MAPA",
             "fragment_id": cited[0]},
            {"entity": "deadline", "attribute": "kind", "value": "submission_deadline",
             "fragment_id": cited[1]},
            {"entity": "deadline", "attribute": "at", "value": "2025-04-15T17:00:00+02:00",
             "fragment_id": cited[1]},
        ],
        "relations": [
            {"type": "HAS_MILESTONE", "source": "cons", "target": "deadline",
             "fragment_id": cited[1]},
        ],
    }  # fmt: skip


async def imported_fragments(world: McpWorld, name: str = "rc.pdf") -> list[int]:
    world.project("demo")
    document_id = world.document(name, fragments(3))
    page = await world.call("fragments_read", project="demo", document_id=document_id)
    return [f["fragment_id"] for f in page["fragments"]]


def table(world: McpWorld, sql: str) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(world.root / "demo" / "db.sqlite")) as db:
        return db.execute(sql).fetchall()


async def test_facts_propose_stores_the_vigy_consultation(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    result = await world.call(
        "facts_propose", project="demo", profile="tender", note="first pass", **vigy(ids)
    )
    assert set(result) == {"run_id", "entity_ids"}
    assert set(result["entity_ids"]) == {"cons", "deadline"}
    [run] = table(world, "SELECT id, client_name, note FROM run")
    assert (run[0], run[2]) == (result["run_id"], "first pass")
    assert run[1] is not None  # the test client names itself
    assert table(world, "SELECT type, status FROM entity ORDER BY id") == [
        ("consultation", "proposed"),
        ("milestone", "proposed"),
    ]
    assert table(world, "SELECT COUNT(*), MIN(status), MAX(status) FROM fact") == [
        (6, "proposed", "proposed")
    ]
    assert table(world, "SELECT type, source_id, target_id, status FROM relation") == [
        (
            "HAS_MILESTONE",
            result["entity_ids"]["cons"],
            result["entity_ids"]["deadline"],
            "proposed",
        )
    ]
    assert table(world, "SELECT name, version FROM project_profile") == [("tender", 5)]


async def test_facts_propose_refuses_bad_lines_and_accepts_them_fixed(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    proposal = vigy(ids)
    proposal["entities"].append({"key": "crit:C1", "type": "criterion", "label": "Price"})
    proposal["facts"] += [
        {"entity": "cons", "attribute": "estimated_amount", "value": 47500.0,
         "fragment_id": ids[2]},
        {"entity": "crit:C1", "attribute": "label", "value": "Prix", "fragment_id": 999},
    ]  # fmt: skip
    proposal["facts"][3]["value"] = "AO"
    proposal["relations"][0]["type"] = "HAS_CRITERION"
    message = await world.error("facts_propose", project="demo", profile="tender", **proposal)
    assert "Nothing written; fix these lines and call again:" in message
    for expected in [
        "facts[3].value: 'AO' is not in vocabulary procedure (allowed: MAPA,",
        "facts[6].unit: money needs a unit from tax_basis, got None "
        "(allowed: HT, TTC, NET_OF_VAT, NOT_STATED)",
        "facts[7].fragment_id: fragment 999 not found in the project",
        "relations[0].target: HAS_CRITERION cannot point to 'milestone' (allowed: criterion)",
    ]:
        assert expected in message
    assert table(world, "SELECT COUNT(*) FROM run") == [(0,)]
    assert table(world, "SELECT COUNT(*) FROM entity") == [(0,)]
    assert table(world, "SELECT COUNT(*) FROM project_profile") == [(0,)]

    proposal["facts"][3]["value"] = "MAPA"
    proposal["facts"][6]["unit"] = "HT"
    proposal["facts"][7]["fragment_id"] = ids[2]
    proposal["relations"][0]["type"] = "HAS_MILESTONE"
    result = await world.call("facts_propose", project="demo", profile="tender", **proposal)
    assert set(result["entity_ids"]) == {"cons", "deadline", "crit:C1"}


async def test_facts_propose_many_valued_and_single_valued_attributes(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    issue = {
        "entities": [{"key": "i1", "type": "issue", "label": "Deadline differs"}],
        "facts": [
            {"entity": "i1", "attribute": "kind", "value": "contradiction", "fragment_id": ids[0]},
            {"entity": "i1", "attribute": "summary", "value": "RC and AE differ",
             "fragment_id": ids[0]},
            {"entity": "i1", "attribute": "evidence", "value": "RC: 15/04", "fragment_id": ids[0]},
            {"entity": "i1", "attribute": "evidence", "value": "AE: 16/04", "fragment_id": ids[1]},
        ],
    }  # fmt: skip
    await world.call("facts_propose", project="demo", profile="tender", **issue)
    twice = vigy(ids)
    twice["facts"].append(
        {"entity": "cons", "attribute": "buyer", "value": "Mairie", "fragment_id": ids[0]}
    )
    assert "facts[6].attribute: entity 'cons' already has 'buyer' from fragment" in (
        await world.error("facts_propose", project="demo", profile="tender", **twice)
    )
    twice["facts"][6]["fragment_id"] = ids[2]  # another fragment: another source
    await world.call("facts_propose", project="demo", profile="tender", **twice)


async def test_facts_propose_refuses_an_attribute_already_stored_from_the_fragment(
    world: McpWorld,
) -> None:
    ids = await imported_fragments(world)
    first = await world.call("facts_propose", project="demo", profile="tender", **vigy(ids))
    cons = first["entity_ids"]["cons"]

    def again(fragment_id: int) -> list[dict[str, Any]]:
        return [{"entity": cons, "attribute": "buyer", "value": "Mairie",
                 "fragment_id": fragment_id}]  # fmt: skip

    assert (
        f"facts[0].attribute: entity {cons} already has 'buyer' from fragment {ids[0]}"
        in await world.error("facts_propose", project="demo", profile="tender", facts=again(ids[0]))
    )
    with closing(sqlite3.connect(world.root / "demo" / "db.sqlite")) as db, db:
        db.execute("UPDATE fact SET status = 'rejected' WHERE attribute = 'buyer'")  # the UI
    await world.call("facts_propose", project="demo", profile="tender", facts=again(ids[0]))


async def test_facts_list_shows_a_value_confirmed_by_three_documents(world: McpWorld) -> None:
    rc, ccap, cctp = [
        (await imported_fragments(world, name))[0] for name in ("rc.pdf", "ccap.pdf", "cctp.pdf")
    ]
    proposal = vigy([rc, rc])
    proposal["facts"] += [
        {"entity": "cons", "attribute": "reference", "value": "2025-MOE-01", "fragment_id": cited}
        for cited in (ccap, cctp)
    ]
    await world.call("facts_propose", project="demo", profile="tender", **proposal)
    page = await world.call("facts_list", project="demo", attribute="reference")
    [reference] = page["entities"][0]["attributes"]
    assert reference["agreement"] == "confirmed"
    [value] = reference["values"]
    assert value["value"] == "2025-MOE-01"
    assert [(f["fragment_id"], f["document"]) for f in value["facts"]] == [
        (rc, "rc.pdf"),
        (ccap, "ccap.pdf"),
        (cctp, "cctp.pdf"),
    ]


async def test_facts_list_shows_a_conflict_with_both_values(world: McpWorld) -> None:
    rc = await imported_fragments(world, "rc.pdf")
    ccap = await imported_fragments(world, "ccap.pdf")
    proposal = vigy(rc)
    proposal["facts"] += [
        {"entity": "cons", "attribute": "execution_duration", "value": months,
         "unit": "months", "fragment_id": cited}
        for months, cited in ((12, rc[1]), (10, ccap[0]))
    ]  # fmt: skip
    await world.call("facts_propose", project="demo", profile="tender", **proposal)
    page = await world.call("facts_list", project="demo", attribute="execution_duration")
    [duration] = page["entities"][0]["attributes"]
    assert duration["agreement"] == "conflict"
    assert [
        (v["value"], v["unit"], [(f["fragment_id"], f["document"]) for f in v["facts"]])
        for v in duration["values"]
    ] == [(12, "months", [(rc[1], "rc.pdf")]), (10, "months", [(ccap[0], "ccap.pdf")])]


async def test_facts_propose_tender_v3_amounts_and_mission_elements(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    v3 = {
        "entities": [
            {"key": "p1", "type": "penalty", "label": "Delay"},
            {"key": "p2", "type": "penalty", "label": "Absence"},
            {"key": "pro", "type": "mission_element", "label": "PRO"},
        ],
        "facts": [
            {"entity": "p1", "attribute": "amount", "value": 150, "unit": "NOT_STATED",
             "fragment_id": ids[0]},
            {"entity": "p2", "attribute": "amount", "value": 500, "unit": "NET_OF_VAT",
             "fragment_id": ids[0]},
            {"entity": "pro", "attribute": "code", "value": "PRO", "fragment_id": ids[1]},
            {"entity": "pro", "attribute": "already_done", "value": True, "fragment_id": ids[1]},
            {"entity": "pro", "attribute": "remunerated", "value": True, "fragment_id": ids[1]},
        ] + [
            {"entity": key, "attribute": attribute, "value": value, "fragment_id": ids[0]}
            for key, kind in (("p1", "delay"), ("p2", "absence"))
            for attribute, value in (("label", f"{kind} penalty"), ("kind", kind))
        ],
    }  # fmt: skip
    await world.call("facts_propose", project="demo", profile="tender", **v3)
    v3["facts"][2]["value"] = "PROJET"
    assert (
        "facts[2].value: 'PROJET' is not in vocabulary mission_code (allowed: ESQ, DIAG, EP, "
        "APS, APD, PRO, ACT, AMT, VISA, EXE, DET, AOR, OPC, SSI, OTHER)"
        in await world.error("facts_propose", project="demo", profile="tender", **v3)
    )


async def test_facts_propose_moves_a_project_from_tender_v3_to_the_loaded_version(
    world: McpWorld,
) -> None:
    ids = await imported_fragments(world)
    with closing(sqlite3.connect(world.root / "demo" / "db.sqlite")) as db, db:
        db.execute("INSERT INTO project_profile (id, name, version) VALUES (1, 'tender', 3)")
    await world.call("facts_propose", project="demo", profile="tender", **vigy(ids))
    assert table(world, "SELECT name, version FROM project_profile") == [("tender", 5)]


async def test_facts_propose_refuses_a_project_bound_to_a_newer_version(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    with closing(sqlite3.connect(world.root / "demo" / "db.sqlite")) as db, db:
        db.execute("INSERT INTO project_profile (id, name, version) VALUES (1, 'tender', 6)")
    assert "Project demo uses profile tender v6; core has v5" in await world.error(
        "facts_propose", project="demo", profile="tender", **vigy(ids)
    )
    assert table(world, "SELECT COUNT(*) FROM run") == [(0,)]


async def test_facts_propose_targets_an_entity_of_an_earlier_run(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    first = await world.call("facts_propose", project="demo", profile="tender", **vigy(ids))
    cons = first["entity_ids"]["cons"]
    later = await world.call(
        "facts_propose",
        project="demo",
        profile="tender",
        facts=[{"entity": cons, "attribute": "is_split_into_lots", "value": False,
                "fragment_id": ids[2]}],
    )  # fmt: skip
    assert later["entity_ids"] == {}
    assert table(world, f"SELECT run_id FROM fact WHERE entity_id = {cons} ORDER BY id")[-1] == (
        later["run_id"],
    )


async def test_facts_propose_refuses_a_new_entity_without_its_required_attribute(
    world: McpWorld,
) -> None:
    ids = await imported_fragments(world)
    criterion = {
        "entities": [{"key": "crit:C1", "type": "criterion", "label": "Price"}],
        "facts": [{"entity": "crit:C1", "attribute": "weight", "value": 40, "fragment_id": ids[0]}],
    }
    assert "entities[0].attributes: required attribute 'label' has no fact in this call" in (
        await world.error("facts_propose", project="demo", profile="tender", **criterion)
    )


async def test_facts_propose_refuses_an_unknown_profile_project_or_size(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    await world.call("facts_propose", project="demo", profile="tender", **vigy(ids))
    assert "Profile audit not found" in await world.error(
        "facts_propose", project="demo", profile="audit", **vigy(ids)
    )
    assert "proposal: must hold 1 to 500 lines (entities, facts and relations), got 0" in (
        await world.error("facts_propose", project="demo", profile="tender")
    )
    assert "Project nope not found" in await world.error(
        "facts_propose", project="nope", profile="tender", **vigy(ids)
    )


async def test_facts_propose_refuses_a_project_bound_to_another_profile(
    world: McpWorld,
) -> None:
    ids = await imported_fragments(world)
    with closing(sqlite3.connect(world.root / "demo" / "db.sqlite")) as db, db:
        db.execute("INSERT INTO project_profile (id, name, version) VALUES (1, 'audit', 1)")
    assert "Project demo uses profile audit" in await world.error(
        "facts_propose", project="demo", profile="tender", **vigy(ids)
    )


async def test_facts_list_filters_and_paginates(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    result = await world.call("facts_propose", project="demo", profile="tender", **vigy(ids))
    cons, deadline = result["entity_ids"]["cons"], result["entity_ids"]["deadline"]

    page = await world.call("facts_list", project="demo", limit=1)
    assert (page["total"], page["next_offset"]) == (2, 1)
    [entity] = page["entities"]
    assert {k: v for k, v in entity.items() if k not in {"attributes", "relations"}} == {
        "id": cons,
        "type": "consultation",
        "label": "Vigy",
        "status": "proposed",
        "run_id": result["run_id"],
    }
    assert [a["attribute"] for a in entity["attributes"]] == [
        "buyer",
        "title",
        "reference",
        "procedure",
    ]
    reference = entity["attributes"][2]
    assert reference == {
        "attribute": "reference",
        "agreement": "single",
        "values": [
            {
                "value": "2025-MOE-01",
                "unit": None,
                "facts": [
                    {
                        "fact_id": reference["values"][0]["facts"][0]["fact_id"],
                        "fragment_id": ids[0],
                        "document": "rc.pdf",
                        "raw_text": "Référence : 2025-MOE-01",
                        "status": "proposed",
                        "run_id": result["run_id"],
                        "reviewed_at": None,
                        "review_note": None,
                    }
                ],
            }
        ],
    }
    assert [(r["type"], r["target_id"]) for r in entity["relations"]] == [
        ("HAS_MILESTONE", deadline)
    ]
    second = await world.call("facts_list", project="demo", offset=1, limit=1)
    assert ([e["id"] for e in second["entities"]], second["next_offset"]) == ([deadline], None)

    milestones = await world.call("facts_list", project="demo", entity_type="milestone")
    assert [e["id"] for e in milestones["entities"]] == [deadline]
    by_attribute = await world.call("facts_list", project="demo", attribute="at")
    assert [
        (e["id"], [a["attribute"] for a in e["attributes"]]) for e in by_attribute["entities"]
    ] == [(deadline, ["at"])]
    proposed = await world.call("facts_list", project="demo", status="proposed")
    assert proposed["total"] == 2
    validated = await world.call("facts_list", project="demo", status="validated")
    assert (validated["entities"], validated["total"], validated["next_offset"]) == ([], 0, None)
    assert "status: must be one of proposed, validated, rejected, got 'done'" in (
        await world.error("facts_list", project="demo", status="done")
    )
    assert "limit: must be between 1 and 50, got 0" in (
        await world.error("facts_list", project="demo", limit=0)
    )


STATUS_WORDS = ("validate", "reject", "review", "status", "undo", "resolve", "approve")


async def test_no_tool_changes_a_status(world: McpWorld) -> None:
    async with Client(streamable_http_client(f"{BASE_URL}/mcp/", http_client=world.http)) as c:
        tools = (await c.list_tools()).tools
    assert not [t.name for t in tools if any(word in t.name for word in STATUS_WORDS)]
    propose = next(t for t in tools if t.name == "facts_propose")
    fact_schema = propose.input_schema["$defs"]["FactIn"]["properties"]
    assert "status" not in fact_schema
    assert "status" not in propose.input_schema["properties"]


async def test_facts_propose_writes_proposed_whatever_status_is_sent(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    proposal = vigy(ids)
    proposal["entities"][0]["status"] = "validated"
    for line in proposal["facts"]:
        line["status"] = "validated"
    proposal["relations"][0]["status"] = "rejected"
    await world.call("facts_propose", project="demo", profile="tender", **proposal)
    for name in ("entity", "fact", "relation"):
        assert table(world, f"SELECT DISTINCT status FROM {name}") == [("proposed",)]


async def test_facts_list_shows_review_notes(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    result = await world.call("facts_propose", project="demo", profile="tender", **vigy(ids))
    cons = result["entity_ids"]["cons"]
    store = SqliteFactStore(world.root)
    entity = store.entity(DEMO, cons)
    assert entity is not None
    buyer = entity.facts[0].id
    ReviewFact(store, FixedReviewClock(), ProjectLocks()).execute(
        DEMO, buyer, ReviewDecision.REJECT, "the buyer is the municipality"
    )
    page = await world.call("facts_list", project="demo", status="rejected")
    [listed] = page["entities"]
    [fact] = listed["attributes"][0]["values"][0]["facts"]
    assert (fact["fact_id"], fact["status"], fact["review_note"]) == (
        buyer,
        "rejected",
        "the buyer is the municipality",
    )
    assert fact["reviewed_at"].startswith("2026-12-12T09:00:00")


class FixedReviewClock:
    def now(self) -> datetime:
        return NOW


def pro_already_done_but_remunerated(ids: list[int]) -> dict[str, Any]:
    return {
        "entities": [{"key": "pro", "type": "mission_element", "label": "PRO (CCAP)"}],
        "facts": [
            {"entity": "pro", "attribute": "code", "value": "PRO", "fragment_id": ids[0]},
            {"entity": "pro", "attribute": "already_done", "value": True, "fragment_id": ids[0]},
            {"entity": "pro", "attribute": "remunerated", "value": True, "fragment_id": ids[1]},
        ],
    }  # fmt: skip


async def test_checks_run_writes_alerts_only_and_is_idempotent(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    proposal = pro_already_done_but_remunerated(ids)
    await world.call("facts_propose", project="demo", profile="tender", **proposal)
    facts_before = table(world, "SELECT * FROM fact")
    result = await world.call("checks_run", project="demo")
    assert "mission_scope_consistent" in result["checks"]
    assert "unresolved_reference" not in result["checks"]
    assert result["counts"] == {"error": 0, "warning": 1, "info": 0, "dismissed": 0}
    [alert] = result["alerts"]
    assert (result["total"], result["next_offset"]) == (1, None)
    assert alert["check_id"] == "mission_scope_consistent"
    assert alert["severity"] == "warning"
    assert (
        alert["message"] == "Mission PRO: already done (rc.pdf p. 1) but remunerated (rc.pdf p. 1)"
    )
    assert [
        (f["fragment_id"], f["document"], f["attribute"], f["status"]) for f in alert["facts"]
    ] == [
        (ids[0], "rc.pdf", "already_done", "proposed"),
        (ids[1], "rc.pdf", "remunerated", "proposed"),
    ]
    assert alert["proposed_facts"] == 2
    assert (alert["dismissed_at"], alert["dismiss_note"]) == (None, None)
    assert table(world, "SELECT * FROM fact") == facts_before
    assert await world.call("checks_run", project="demo") == result


def conflicting_component(ids: list[int]) -> dict[str, Any]:
    """An architecture proposal: one component whose technology differs by fragment."""
    return {
        "entities": [{"key": "web", "type": "component", "label": "Web server"}],
        "facts": [
            {"entity": "web", "attribute": "name", "value": "Web server", "fragment_id": ids[0]},
            {"entity": "web", "attribute": "technology", "value": "Tomcat",
             "fragment_id": ids[0]},
            {"entity": "web", "attribute": "technology", "value": "Jetty",
             "fragment_id": ids[1]},
        ],
    }  # fmt: skip


async def test_facts_propose_without_profile_uses_the_project_profile(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    world.bind("demo", "architecture", 1)
    refused = await world.error(
        "facts_propose", project="demo", profile="tender", **conflicting_component(ids)
    )
    assert "Project demo uses profile architecture" in refused
    result = await world.call("facts_propose", project="demo", **conflicting_component(ids))
    assert set(result["entity_ids"]) == {"web"}
    # Bound to v1, the project is bound to the loaded v4 by its write.
    assert table(world, "SELECT name, version FROM project_profile") == [("architecture", 4)]


def architecture_links(ids: list[int]) -> dict[str, Any]:
    """Entities linked by the relation types architecture v2 adds."""
    return {
        "entities": [
            {"key": "dat", "type": "source_document", "label": "DAT"},
            {"key": "srv-dat", "type": "server", "label": "srv-odb-p01 (DAT)"},
            {"key": "srv-cmdb", "type": "server", "label": "srv-odb-p01 (CMDB)"},
            {"key": "flow", "type": "flow", "label": "F03"},
            {"key": "issue", "type": "issue", "label": "RAM differs"},
            {"key": "d1", "type": "decision", "label": "D1"},
            {"key": "julien", "type": "person", "label": "Julien Roussel"},
        ],
        "facts": [
            {"entity": "dat", "attribute": "kind", "value": "DAT", "fragment_id": ids[0]},
            {"entity": "dat", "attribute": "title", "value": "DAT ODYSSEE", "fragment_id": ids[0]},
            {"entity": "srv-dat", "attribute": "hostname", "value": "srv-odb-p01",
             "fragment_id": ids[0]},
            {"entity": "srv-cmdb", "attribute": "hostname", "value": "srv-odb-p01",
             "fragment_id": ids[1]},
            {"entity": "flow", "attribute": "description", "value": "Database access",
             "fragment_id": ids[1]},
            {"entity": "issue", "attribute": "kind", "value": "contradiction",
             "fragment_id": ids[0]},
            {"entity": "issue", "attribute": "summary", "value": "RAM differs",
             "fragment_id": ids[0]},
            {"entity": "d1", "attribute": "statement", "value": "Upgrade PostgreSQL",
             "fragment_id": ids[2]},
            {"entity": "julien", "attribute": "name", "value": "Julien Roussel",
             "fragment_id": ids[2]},
        ],
        "relations": [
            {"type": "CONCERNS_SERVER", "source": "issue", "target": "srv-dat",
             "fragment_id": ids[0]},
            {"type": "SAME_SERVER_AS", "source": "srv-cmdb", "target": "srv-dat",
             "fragment_id": ids[1]},
            {"type": "CARRIED_BY", "source": "d1", "target": "julien", "fragment_id": ids[2]},
            {"type": "ATTENDED", "source": "julien", "target": "dat", "fragment_id": ids[2]},
        ],
    }  # fmt: skip


async def test_facts_propose_accepts_the_links_of_architecture_v2(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    world.bind("demo", "architecture", 2)
    await world.call("facts_propose", project="demo", **architecture_links(ids))
    assert table(world, "SELECT type FROM relation ORDER BY id") == [
        ("CONCERNS_SERVER",),
        ("SAME_SERVER_AS",),
        ("CARRIED_BY",),
        ("ATTENDED",),
    ]


async def test_facts_propose_refuses_a_v2_link_between_wrong_types(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    world.bind("demo", "architecture", 2)
    proposal = architecture_links(ids)
    proposal["relations"][0]["source"] = "flow"  # CONCERNS_SERVER from a flow
    proposal["relations"][1]["target"] = "flow"  # SAME_SERVER_AS to a flow
    message = await world.error("facts_propose", project="demo", **proposal)
    assert "relations[0].source:" in message
    assert "(allowed: decision, issue)" in message
    assert "relations[1].target:" in message
    assert "(allowed: server)" in message
    assert table(world, "SELECT COUNT(*) FROM relation") == [(0,)]
    assert table(world, "SELECT COUNT(*) FROM entity") == [(0,)]


async def test_facts_propose_without_profile_on_an_unbound_project(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    assert "Project demo has no profile: choose one in the UI or pass profile" in (
        await world.error("facts_propose", project="demo", **conflicting_component(ids))
    )
    assert table(world, "SELECT COUNT(*) FROM entity") == [(0,)]


async def test_checks_run_runs_the_checks_of_the_project_profile_only(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    world.bind("demo", "architecture", 1)
    await world.call("facts_propose", project="demo", **conflicting_component(ids))
    result = await world.call("checks_run", project="demo")
    assert result["checks"] == [
        "conflicting_values",
        "server_attribute_mismatch",
        "server_missing_from_inventory",
        "stated_count_mismatch",
        "ip_outside_environment_range",
        "flow_breaks_zone_rule",
        "unencrypted_flow",
        "flow_without_matrix_entry",
        "service_level_mismatch",
        "decommissioned_still_in_service",
        "end_of_life_os",
    ]
    assert result["skipped"] == []
    [alert] = result["alerts"]
    assert alert["check_id"] == "conflicting_values"
    assert alert["message"] == (
        "Web server (component), technology: Tomcat (rc.pdf p. 1) vs Jetty (rc.pdf p. 1)"
    )


async def test_checks_run_on_a_tender_project_skips_its_unimplemented_checks(
    world: McpWorld,
) -> None:
    ids = await imported_fragments(world)
    await world.call(
        "facts_propose", project="demo", profile="tender", **pro_already_done_but_remunerated(ids)
    )
    result = await world.call("checks_run", project="demo")
    assert result["skipped"] == ["required_document_without_listing", "unresolved_reference"]
    assert len(result["checks"]) == 9


async def test_alerts_list_filters_and_pages(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    proposal = pro_already_done_but_remunerated(ids)
    await world.call("facts_propose", project="demo", profile="tender", **proposal)
    assert (await world.call("alerts_list", project="demo"))["total"] == 0  # not run yet
    await world.call("checks_run", project="demo")
    page = await world.call("alerts_list", project="demo", severity="warning", limit=1)
    assert (len(page["alerts"]), page["total"], page["next_offset"]) == (1, 1, None)
    assert (await world.call("alerts_list", project="demo", severity="error"))["total"] == 0
    other = await world.call("alerts_list", project="demo", check_id="conflicting_values")
    assert other["total"] == 0
    with closing(sqlite3.connect(world.root / "demo" / "db.sqlite")) as db, db:
        db.execute("UPDATE alert SET dismissed_at = '2026-12-14T09:00:00+00:00'")
    assert (await world.call("alerts_list", project="demo"))["total"] == 0
    [dismissed] = (await world.call("alerts_list", project="demo", include_dismissed=True))[
        "alerts"
    ]
    assert dismissed["dismissed_at"].startswith("2026-12-14T09:00:00")
    assert "severity: must be one of info, warning, error, got 'fatal'" in await world.error(
        "alerts_list", project="demo", severity="fatal"
    )
    assert "limit: must be between 1 and 50, got 0" in await world.error(
        "alerts_list", project="demo", limit=0
    )


async def test_checks_run_on_a_project_without_facts_or_unknown(world: McpWorld) -> None:
    world.project("demo")
    result = await world.call("checks_run", project="demo")
    assert (result["checks"], result["skipped"], result["total"]) == ([], [], 0)
    assert "Project missing not found" in await world.error("checks_run", project="missing")


async def test_graph_schema_describes_the_projection(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    proposal = pro_already_done_but_remunerated(ids)
    await world.call("facts_propose", project="demo", profile="tender", **proposal)
    await world.call("checks_run", project="demo")
    schema = await world.call("graph_schema", project="demo")
    labels = {label["label"]: label for label in schema["labels"]}
    assert {name: label["count"] for name, label in labels.items()} == {
        "Alert": 1,
        "Document": 1,
        "Entity": 1,
        "Fragment": 2,
        "mission_element": 1,
    }
    assert {"already_done", "code", "entity_id", "remunerated"} <= set(
        labels["mission_element"]["properties"]
    )
    assert {edge["type"]: edge["count"] for edge in schema["edge_types"]} == {
        "FLAGS": 1,
        "PART_OF": 2,
        "SOURCED_FROM": 3,
    }
    assert (schema["nodes"], schema["edges"]) == (5, 6)
    assert len(schema["examples"]) == 5
    assert (world.root / "demo" / "graph.grafeo").is_file()
    assert "Project missing not found" in await world.error("graph_schema", project="missing")


async def test_graph_query_returns_rows_nodes_and_edges(world: McpWorld) -> None:
    ids = await imported_fragments(world)
    proposal = pro_already_done_but_remunerated(ids)
    created = await world.call("facts_propose", project="demo", profile="tender", **proposal)
    pro = created["entity_ids"]["pro"]
    examples = (await world.call("graph_schema", project="demo"))["examples"]
    result = await world.call("graph_query", project="demo", query=examples[0]["query"])
    assert result == {
        "columns": ["code", "inc", "done", "rem", "opt"],
        "rows": [["PRO", [], [True], [True], []]],
        "truncated": False,
    }
    result = await world.call(
        "graph_query",
        project="demo",
        query="MATCH (m:mission_element)-[s:SOURCED_FROM {attribute: 'remunerated'}]->(f) "
        "RETURN m, s, f.pages",
    )
    [[node, edge, pages]] = result["rows"]
    assert node == {
        "key": f"entity:{pro}",
        "labels": ["Entity", "mission_element"],
        "entity_id": pro,
        "label": "PRO (CCAP)",
        "type": "mission_element",
        "status": "proposed",
    }
    assert (edge["type"], edge["source"], edge["target"]) == (
        "SOURCED_FROM",
        f"entity:{pro}",
        f"fragment:{ids[1]}",
    )
    assert (edge["attribute"], edge["status"], pages) == ("remunerated", "proposed", [1])
    gql = await world.call(
        "graph_query", project="demo", query="MATCH (d:Document) RETURN d.file_name", language="gql"
    )
    assert gql["rows"] == [["rc.pdf"]]


async def test_graph_query_is_read_only_and_bounded(world: McpWorld) -> None:
    world.project("demo")
    message = await world.error("graph_query", project="demo", query="CREATE (:X)")
    assert message.endswith(": graph_query is read-only")
    message = await world.error(
        "graph_query", project="demo", query="LOAD CSV FROM 'file:///etc/passwd' AS l RETURN l"
    )
    assert "no external access" in message
    message = await world.error("graph_query", project="demo", query="MATCH (n RETURN n")
    assert "syntax error" in message
    result = await world.call(
        "graph_query", project="demo", query="UNWIND range(1, 501) AS x RETURN x", limit=500
    )
    assert (len(result["rows"]), result["truncated"]) == (500, True)
    message = await world.error("graph_query", project="demo", query="RETURN 1", limit=501)
    assert message.endswith("limit: must be between 1 and 500, got 501")
    message = await world.error("graph_query", project="demo", query="RETURN 1", language="sql")
    assert message.endswith("language: must be one of cypher, gql, got 'sql'")
    assert table(world, "SELECT COUNT(*) FROM entity") == [(0,)]


def code_archive(world: McpWorld) -> tuple[int, list[int]]:
    """A code archive of three fragments; its id and their fragment ids."""
    document = world.store.add(DEMO, DocumentFileName("app.zip"), NOW, Importer.CODE)
    world.store.complete(
        DEMO,
        document.id,
        [
            Fragment(
                0,
                '# file: app/api.py, lines 3-8\n@router.post("/users")\ndef create(): ...',
                ("app/api.py", "create"),
                (),
                (),
                CodeLocation("python", "app/api.py", 3, 8),
            ),
            Fragment(
                1,
                "# file: app/models.py, lines 1-4\nclass User(Base): ...",
                ("app/models.py", "User"),
                (),
                (),
                CodeLocation("python", "app/models.py", 1, 4),
            ),
            Fragment(
                2,
                "# file: db/schema.sql, lines 1-1\nCREATE TABLE users (id int);",
                ("db/schema.sql", "CREATE TABLE users"),
                (),
                (),
                CodeLocation("sql", "db/schema.sql", 1, 1),
            ),
        ],
        None,
        None,
        ArchiveCounts(3, 0, 12),
    )
    stored = world.store.fragments(DEMO, document.id, FragmentFilter(), 0, 10)
    return document.id, [s.id for s in stored]


async def test_a_code_archive_is_read_with_its_files_and_lines(world: McpWorld) -> None:
    world.project("demo")
    document_id, ids = code_archive(world)

    [document] = await world.call("documents_list", project="demo")
    assert {key: document[key] for key in ("importer", "page_count")} == {
        "importer": "code",
        "page_count": 0,
    }
    assert (document["file_count"], document["error_count"], document["skipped_count"]) == (
        3,
        0,
        12,
    )
    outline = await world.call("document_outline", project="demo", document_id=document_id)
    assert [entry["headings"] for entry in outline["entries"]] == [
        ["app/api.py", "create"],
        ["app/models.py", "User"],
        ["db/schema.sql", "CREATE TABLE users"],
    ]
    page = await world.call(
        "fragments_read", project="demo", document_id=document_id, section="app/models.py"
    )
    [fragment] = page["fragments"]
    assert {key: fragment[key] for key in ("language", "path", "line_start", "line_end")} == {
        "language": "python",
        "path": "app/models.py",
        "line_start": 1,
        "line_end": 4,
    }
    [hit] = (await world.call("fragments_search", project="demo", query="router"))["hits"]
    assert (hit["fragment_id"], hit["path"], hit["line_start"]) == (ids[0], "app/api.py", 3)
    [got] = (await world.call("fragments_get", project="demo", fragment_ids=[ids[2]]))["fragments"]
    assert (got["language"], got["path"], got["line_end"]) == ("sql", "db/schema.sql", 1)


async def test_facts_propose_maps_code_with_the_code_python_profile(world: McpWorld) -> None:
    world.project("demo")
    _, ids = code_archive(world)
    entities = [
        {"key": "ep", "type": "endpoint", "label": "POST /users"},
        {"key": "fn", "type": "function", "label": "create"},
        {"key": "user", "type": "data_entity", "label": "User"},
        {"key": "users", "type": "table", "label": "users"},
    ]
    facts = [
        {"entity": "ep", "attribute": "method", "value": "POST", "fragment_id": ids[0]},
        {"entity": "ep", "attribute": "route", "value": "/users", "fragment_id": ids[0]},
        {"entity": "fn", "attribute": "name", "value": "create", "fragment_id": ids[0]},
        {"entity": "fn", "attribute": "qualified_name", "value": "app.api.create",
         "fragment_id": ids[0]},
        {"entity": "fn", "attribute": "kind", "value": "function", "fragment_id": ids[0]},
        {"entity": "user", "attribute": "name", "value": "User", "fragment_id": ids[1]},
        {"entity": "user", "attribute": "kind", "value": "orm_model", "fragment_id": ids[1]},
        {"entity": "users", "attribute": "name", "value": "users", "fragment_id": ids[2]},
        {"entity": "users", "attribute": "kind", "value": "table", "fragment_id": ids[2]},
        {"entity": "users", "attribute": "columns", "value": "id int", "fragment_id": ids[2]},
    ]  # fmt: skip
    wrong = [{"type": "HANDLED_BY", "source": "fn", "target": "fn", "fragment_id": ids[0]}]
    message = await world.error(
        "facts_propose",
        project="demo",
        profile="code_python",
        entities=entities,
        facts=facts,
        relations=wrong,
    )
    assert "relations[0].source: HANDLED_BY cannot start from 'function'" in message

    relations = [
        {"type": "HANDLED_BY", "source": "ep", "target": "fn", "fragment_id": ids[0]},
        {"type": "MAPS_TO", "source": "user", "target": "users", "fragment_id": ids[1]},
    ]
    result = await world.call(
        "facts_propose",
        project="demo",
        profile="code_python",
        entities=entities,
        facts=facts,
        relations=relations,
    )
    assert set(result["entity_ids"]) == {"ep", "fn", "user", "users"}
    assert table(world, "SELECT type FROM relation ORDER BY id") == [
        ("HANDLED_BY",),
        ("MAPS_TO",),
    ]
