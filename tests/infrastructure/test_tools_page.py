"""Tools page: Swagger-like MCP explorer over a real in-memory MCP session (spec: ui.md)."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import UiWorld
from nicegui import ui
from nicegui.testing import User, user_simulation

from factweave.domain.documents import DocumentFileName, Fragment, FragmentFilter
from factweave.domain.projects import ProjectName
from factweave.infrastructure.web.i18n import t
from factweave.infrastructure.web.tools_page import (
    FORM_MODE,
    JSON_MODE,
    WRITE_WARNING,
    default_arguments,
    parse_form_value,
)

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]
DEMO = ProjectName("demo")
NOW = datetime(2026, 12, 14, tzinfo=UTC)


def seed_demo(world: UiWorld) -> int:
    (world.root / "demo" / "files").mkdir(parents=True, exist_ok=True)
    doc = world.store.add(DEMO, DocumentFileName("rc.pdf"), NOW)
    world.store.complete(
        DEMO,
        doc.id,
        [Fragment(0, "La commune de Vigy lance une consultation.", ("Objet",), (1,), ())],
        "{}",
    )
    [fragment] = world.store.fragments(DEMO, doc.id, FragmentFilter(), 0, 1)
    return fragment.id


def badge_text(user: User, marker: str) -> str:
    [element] = user.find(marker=marker).elements
    assert isinstance(element, ui.badge)
    return element.text


def response_json(user: User) -> dict[str, Any]:
    [editor] = user.find(marker="response-json").elements
    assert isinstance(editor, ui.json_editor)
    text = editor.properties["content"]["text"]  # type: ignore[index]
    parsed = json.loads(text)
    assert isinstance(parsed, dict)
    return parsed


def response_error(user: User) -> str:
    [label] = user.find(marker="response-error").elements
    assert isinstance(label, ui.label)
    return label.text


async def until(check: Callable[[], bool]) -> None:
    for _ in range(100):
        if check():
            return
        await asyncio.sleep(0.02)
    assert check()


async def open_tools(user: User) -> None:
    await user.open("/tools")
    await user.should_see(marker="tool-list")


async def select_tool(user: User, name: str) -> None:
    user.find(marker=f"tool-{name}").click()
    await user.should_see(name, marker="tool-name")
    await until(
        lambda: any(
            isinstance(e, ui.label) and e.text == name
            for e in user.find(marker="tool-name").elements
        )
    )


async def test_header_links_to_tools_and_lists_all_tools(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        user.find(marker="nav-tools").click()
        await user.should_see(marker="tool-list")
        for name in (
            "projects_list",
            "documents_list",
            "document_outline",
            "fragments_read",
            "fragments_search",
            "fragments_get",
            "profiles_list",
            "profile_read",
            "facts_propose",
            "facts_list",
        ):
            await user.should_see(marker=f"tool-{name}")
            expected_kind = "writes" if name == "facts_propose" else "read-only"
            assert badge_text(user, f"tool-kind-{name}") == expected_kind


async def test_execute_read_only_tool_via_form(make_ui: MakeUi) -> None:
    world = make_ui()
    fragment_id = seed_demo(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_tools(user)
        await select_tool(user, "fragments_search")
        user.find(marker="arg-project").type("demo")
        user.find(marker="arg-query").type("Vigy")
        user.find(marker="execute").click()
        await user.should_see(marker="response-json")
        assert badge_text(user, "response-status") == "OK"
        payload = response_json(user)
        assert payload["total"] == 1
        assert payload["hits"][0]["fragment_id"] == fragment_id


async def test_facts_propose_writes_with_explorer_client_and_shows_errors(
    make_ui: MakeUi,
) -> None:
    world = make_ui()
    fragment_id = seed_demo(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_tools(user)
        await select_tool(user, "facts_propose")
        await user.should_see(t(WRITE_WARNING), marker="write-warning")

        [toggle] = user.find(marker="args-mode").elements
        assert isinstance(toggle, ui.toggle)
        toggle.value = JSON_MODE
        await user.should_see(marker="args-json")

        bad_payload = {
            "project": "demo",
            "profile": "tender",
            "entities": [{"key": "cons", "type": "consultation", "label": "Vigy"}],
            "facts": [
                {
                    "entity": "cons",
                    "attribute": "procedure",
                    "value": "AO",
                    "fragment_id": fragment_id,
                }
            ],
        }
        [area] = user.find(marker="args-json").elements
        assert isinstance(area, ui.textarea)
        area.value = json.dumps(bad_payload)
        user.find(marker="execute").click()
        await user.should_see(marker="response-error")
        assert badge_text(user, "response-status") == "Error"
        assert "facts[0].value" in response_error(user)
        assert world.facts.runs(DEMO) == []

        good_payload = {
            "project": "demo",
            "profile": "tender",
            "entities": [{"key": "cons", "type": "consultation", "label": "Vigy"}],
            "facts": [
                {
                    "entity": "cons",
                    "attribute": "buyer",
                    "value": "Commune de Vigy",
                    "fragment_id": fragment_id,
                },
                {
                    "entity": "cons",
                    "attribute": "title",
                    "value": "MOE",
                    "fragment_id": fragment_id,
                },
            ],
        }
        area.value = json.dumps(good_payload)
        user.find(marker="execute").click()
        await user.should_see(marker="response-json")
        assert badge_text(user, "response-status") == "OK"
        result = response_json(user)
        assert "cons" in result["entity_ids"]

    [run] = world.facts.runs(DEMO)
    assert run.info.client_name == "factweave-explorer"


async def test_malformed_json_shows_error_without_crashing(make_ui: MakeUi) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await open_tools(user)
        await select_tool(user, "fragments_get")
        user.find(marker="arg-project").type("demo")
        user.find(marker="arg-fragment_ids").type("{not json")
        user.find(marker="execute").click()
        await user.should_see(marker="response-error")
        assert badge_text(user, "response-status") == "Error"
        assert "Invalid arguments" in response_error(user)

        [toggle] = user.find(marker="args-mode").elements
        assert isinstance(toggle, ui.toggle)
        toggle.value = JSON_MODE
        await user.should_see(marker="args-json")
        [area] = user.find(marker="args-json").elements
        assert isinstance(area, ui.textarea)
        area.value = "[1, 2]"
        user.find(marker="execute").click()
        await until(lambda: "must be an object" in response_error(user))

        toggle.value = FORM_MODE
        await user.should_see(marker="arg-project")


def test_default_arguments_and_parse_form_value() -> None:
    schema = {
        "type": "object",
        "properties": {
            "project": {"type": "string"},
            "page": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": None},
            "limit": {"type": "integer", "default": 20},
            "ids": {"type": "array", "items": {"type": "integer"}},
        },
        "required": ["project", "ids"],
    }
    assert default_arguments(schema) == {"project": "", "limit": 20, "ids": []}
    assert parse_form_value("string", "", required=True) == (True, "")
    assert parse_form_value("string", "", required=False) == (False, None)
    assert parse_form_value("integer", 5.0, required=False) == (True, 5)
    assert parse_form_value("integer", None, required=False) == (False, None)
    assert parse_form_value("boolean", True, required=False) == (True, True)
    assert parse_form_value("json", "[1, 2]", required=True) == (True, [1, 2])


async def test_checks_run_warns_it_writes_alerts_only(make_ui: MakeUi) -> None:
    world = make_ui()
    seed_demo(world)
    async with user_simulation(root=world.shell.render) as user:
        await open_tools(user)
        await select_tool(user, "checks_run")
        await user.should_see(t("tools.checks_warning"), marker="write-warning")
