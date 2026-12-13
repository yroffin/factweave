"""The MCP tools, called by a real MCP client over HTTP on the app built by main."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from nicegui.testing.general import nicegui_reset_globals

from factweave.application.reading import MAX_TEXT_PER_READ
from factweave.domain.documents import DocumentFileName, Fragment
from factweave.domain.projects import ProjectName
from factweave.infrastructure.sqlite_documents import SqliteDocumentStore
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
        (self.root / name / "files").mkdir(parents=True)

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


async def test_lists_exactly_the_read_tools(world: McpWorld) -> None:
    async with Client(streamable_http_client(f"{BASE_URL}/mcp/", http_client=world.http)) as c:
        tools = (await c.list_tools()).tools
    assert sorted(t.name for t in tools) == [
        "document_outline",
        "documents_list",
        "fragments_get",
        "fragments_read",
        "fragments_search",
        "profile_read",
        "profiles_list",
        "projects_list",
    ]
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)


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


async def test_projects_list(world: McpWorld) -> None:
    assert await world.call("projects_list") == []
    world.project("tender-b")
    world.project("demo")
    assert await world.call("projects_list") == ["demo", "tender-b"]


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
            "fragment_count": 12,
            "page_count": 2,
            "error": None,
        },
        {
            "id": failed,
            "file_name": "broken.pdf",
            "status": "failed",
            "fragment_count": 0,
            "page_count": 0,
            "error": "Bad PDF",
        },
        {
            "id": failed + 1,
            "file_name": "cctp.docx",
            "status": "importing",
            "fragment_count": 0,
            "page_count": 0,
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
    assert await world.call("document_outline", project="demo", document_id=document_id) == [
        {"headings": ["Règlement"], "first_page": 1, "fragment_count": 1},
        {"headings": ["Règlement", "Article 2"], "first_page": 2, "fragment_count": 2},
        {"headings": ["Annexe"], "first_page": None, "fragment_count": 1},
    ]
    importing = world.document("cctp.pdf")
    assert await world.call("document_outline", project="demo", document_id=importing) == []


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
    [tender] = await world.call("profiles_list")
    assert tender["name"] == "tender"
    assert tender["description"].startswith("French public procurement files")


async def test_profile_read(world: McpWorld) -> None:
    profile = await world.call("profile_read", name="tender")
    assert profile["name"] == "tender"
    assert next(iter(profile)) == "method"
    assert len(profile["method"]) == 8
    assert len(profile["entity_types"]) == 14
    assert len(profile["relation_types"]) == 16
    assert profile["vocabularies"]["tax_basis"] == ["HT", "TTC"]
    consultation = next(e for e in profile["entity_types"] if e["name"] == "consultation")
    assert {
        "name": "procedure",
        "type": "enum",
        "required": False,
        "vocab": "procedure",
    } in consultation["attributes"]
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


async def test_profile_read_unknown(world: McpWorld) -> None:
    assert "Profile nope not found" in await world.error("profile_read", name="nope")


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
