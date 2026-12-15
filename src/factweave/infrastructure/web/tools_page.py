"""MCP explorer page: inspect and execute MCP tools through a real client session.

Spec: docs/specs/ui.md, Tools page.
Never calls any AI (ADR 0001) and keeps domain/application untouched (ADR 0002).
"""

import json
import time
from dataclasses import dataclass
from functools import partial
from typing import Any

from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.types import Implementation, Tool
from nicegui import ui

from factweave.infrastructure.web.i18n import t
from factweave.infrastructure.web.theme import back_link, card, page_column

FORM_MODE = "form"
JSON_MODE = "json"
EXPLORER_CLIENT = Implementation(name="factweave-explorer", version="1.0")
WRITE_WARNING = "tools.propose_warning"
"""Catalogue key of the warning shown above a tool that writes."""
_WARNINGS = {"checks_run": "tools.checks_warning"}
_SELECTED = "bg-indigo-50 text-indigo-700 font-medium"
_READ_ONLY_TREE = {"readOnly": True, "mode": "tree", "mainMenuBar": False}


def _is_read_only(tool: Tool) -> bool:
    return bool(tool.annotations and tool.annotations.read_only_hint)


def _unwrap_schema(schema: dict[str, Any]) -> tuple[str, bool]:
    """Return `(kind, nullable)` for a JSON Schema property."""
    if "anyOf" in schema:
        branches = [branch for branch in schema["anyOf"] if branch.get("type") != "null"]
        nullable = len(branches) < len(schema["anyOf"])
        if len(branches) == 1:
            inner_kind, _ = _unwrap_schema(branches[0])
            return inner_kind, nullable
        return "json", nullable
    schema_type = schema.get("type")
    if schema_type in ("string", "integer", "number", "boolean"):
        return str(schema_type), False
    return "json", False


def default_arguments(input_schema: dict[str, Any]) -> dict[str, Any]:
    """Starter JSON arguments built from a tool's `input_schema`."""
    properties: dict[str, Any] = input_schema.get("properties", {})
    required = set(input_schema.get("required", ()))
    arguments: dict[str, Any] = {}
    for name, prop in properties.items():
        if "default" in prop and prop["default"] is not None:
            arguments[name] = prop["default"]
            continue
        if name not in required:
            continue
        kind, _ = _unwrap_schema(prop)
        if kind == "string":
            arguments[name] = ""
        elif kind in ("integer", "number"):
            arguments[name] = 0
        elif kind == "boolean":
            arguments[name] = False
        elif prop.get("type") == "object":
            arguments[name] = {}
        else:
            arguments[name] = []
    return arguments


def parse_form_value(kind: str, raw: object, *, required: bool) -> tuple[bool, Any]:
    """Convert one form widget value into `(include, parsed_value)`."""
    if kind == "boolean":
        return True, bool(raw)
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        if required and kind == "string":
            return True, ""
        return False, None
    if kind == "integer":
        return True, int(str(raw)) if isinstance(raw, str) else int(raw)  # type: ignore[call-overload]
    if kind == "number":
        return True, float(str(raw)) if isinstance(raw, str) else float(raw)  # type: ignore[arg-type]
    if kind == "json":
        return True, json.loads(str(raw))
    return True, str(raw)


def _format_form_value(kind: str, value: object) -> object:
    if value is None:
        return False if kind == "boolean" else (None if kind in ("integer", "number") else "")
    if kind == "json":
        return json.dumps(value, ensure_ascii=False, indent=2)
    return value


@dataclass
class _Field:
    name: str
    kind: str
    required: bool
    default: Any
    element: Any


class ToolsPage:
    """Renders /tools: Swagger-like explorer over the app's MCPServer."""

    def __init__(self, mcp: MCPServer) -> None:
        self._mcp = mcp

    async def render(self) -> None:
        with page_column("max-w-screen-2xl"):
            back_link(t("common.back_to_projects"), "/")
            with ui.column().classes("gap-1"):
                ui.label(t("tools.title")).classes(
                    "text-2xl font-semibold tracking-tight text-slate-900"
                )
                ui.label(t("tools.subtitle")).classes("text-sm text-slate-500")
            body = ui.row().classes("w-full no-wrap items-start gap-5")

        tools, project_names = await self._load_catalog()
        if not tools:
            with body, card("w-full p-8 items-center text-center"):
                ui.label(t("tools.empty")).classes("text-sm text-slate-500")
            return

        selected: list[Tool] = [tools[0]]
        with body:
            with card("w-64 shrink-0 sticky top-4 p-3 gap-2"):
                ui.label(t("tools.tools")).classes(
                    "text-xs font-semibold uppercase tracking-wider text-slate-400 px-2"
                )
                catalog = ui.column().classes("w-full gap-0.5").mark("tool-list")
            detail = ui.column().classes("grow min-w-0 gap-4")

        def choose(tool: Tool) -> None:
            selected[0] = tool
            fill_catalog()
            fill_detail(tool)

        def fill_catalog() -> None:
            catalog.clear()
            with catalog:
                for tool in tools:
                    read_only = _is_read_only(tool)
                    row = ui.row().classes(
                        "w-full items-center justify-between gap-2 px-2 py-1 rounded-lg "
                        "cursor-pointer hover:bg-slate-50"
                    )
                    if tool.name == selected[0].name:
                        row.classes(_SELECTED)
                    row.mark(f"tool-entry tool-{tool.name}").on("click", partial(choose, tool))
                    with row:
                        ui.label(tool.name).classes("text-sm font-mono truncate")
                        ui.badge(
                            t("tools.read_only") if read_only else t("tools.writes"),
                            color="positive" if read_only else "warning",
                        ).props("outline").mark(f"tool-kind-{tool.name}")

        def fill_detail(tool: Tool) -> None:
            detail.clear()
            with detail:
                self._tool_panel(tool, project_names)

        fill_catalog()
        fill_detail(selected[0])

    async def _load_catalog(self) -> tuple[list[Tool], list[str]]:
        async with Client(self._mcp, client_info=EXPLORER_CLIENT) as client:
            tools = (await client.list_tools()).tools
            result = await client.call_tool("projects_list", {})
        structured = result.structured_content
        names: list[str] = []
        if not result.is_error and isinstance(structured, dict):
            raw = structured.get("result")
            if isinstance(raw, list):
                names = [
                    str(item["name"])
                    for item in raw
                    if isinstance(item, dict) and isinstance(item.get("name"), str)
                ]
        return tools, names

    def _tool_panel(self, tool: Tool, project_names: list[str]) -> None:
        read_only = _is_read_only(tool)
        with card("w-full p-5 gap-3"):
            with (
                ui.row().classes("w-full items-center justify-between gap-3 flex-wrap"),
                ui.row().classes("items-center gap-2.5"),
            ):
                ui.label(tool.name).classes("text-xl font-semibold font-mono text-slate-900").mark(
                    "tool-name"
                )
                ui.badge(
                    t("tools.read_only") if read_only else t("tools.writes"),
                    color="positive" if read_only else "warning",
                ).props("outline").mark("tool-kind")
            if tool.description:
                ui.label(tool.description).classes(
                    "text-sm text-slate-600 leading-relaxed whitespace-pre-wrap"
                ).mark("tool-description")
            if not read_only:
                with ui.row().classes(
                    "w-full items-center gap-2 bg-amber-50 border border-amber-200 "
                    "text-amber-900 px-3 py-2 rounded-lg"
                ):
                    ui.icon("warning_amber", size="sm").classes("text-amber-600")
                    ui.label(t(_WARNINGS.get(tool.name, WRITE_WARNING))).classes(
                        "text-xs font-medium"
                    ).mark("write-warning")

        schema = tool.input_schema
        properties: dict[str, Any] = schema.get("properties", {})
        required = set(schema.get("required", ()))
        fields: list[_Field] = []
        mode_state = [FORM_MODE]

        with card("w-full p-5 gap-4"):
            with ui.row().classes("w-full items-center justify-between gap-3"):
                ui.label(t("tools.arguments")).classes("text-sm font-semibold text-slate-700")
                mode_toggle = (
                    ui.toggle(
                        {FORM_MODE: t("tools.mode_form"), JSON_MODE: t("tools.mode_json")},
                        value=FORM_MODE,
                    )
                    .props("dense unelevated no-caps")
                    .mark("args-mode")
                )

            form_box = ui.column().classes("w-full gap-3")
            with form_box:
                if not properties:
                    ui.label(t("tools.no_argument")).classes("text-sm text-slate-500")
                for name, prop in properties.items():
                    fields.append(
                        self._argument_field(
                            name, prop, required=name in required, project_names=project_names
                        )
                    )

            json_area = (
                ui.textarea(
                    t("tools.arguments_json"),
                    value=json.dumps(default_arguments(schema), ensure_ascii=False, indent=2),
                )
                .props("outlined")
                .classes("w-full font-mono text-sm")
                .mark("args-json")
            )
            json_area.set_visibility(False)

            def collect_form() -> dict[str, Any]:
                collected: dict[str, Any] = {}
                for field in fields:
                    include, parsed = parse_form_value(
                        field.kind, field.element.value, required=field.required
                    )
                    if include:
                        collected[field.name] = parsed
                return collected

            def on_mode_change() -> None:
                target = str(mode_toggle.value)
                if target == mode_state[0]:
                    return
                mode_state[0] = target
                if target == JSON_MODE:
                    try:
                        payload = collect_form()
                    except ValueError:
                        payload = default_arguments(schema)
                    json_area.value = json.dumps(payload, ensure_ascii=False, indent=2)
                    form_box.set_visibility(False)
                    json_area.set_visibility(True)
                else:
                    try:
                        parsed = json.loads(json_area.value or "{}")
                    except ValueError:
                        parsed = None
                    if isinstance(parsed, dict):
                        for field in fields:
                            if field.name in parsed:
                                field.element.value = _format_form_value(
                                    field.kind, parsed[field.name]
                                )
                    json_area.set_visibility(False)
                    form_box.set_visibility(True)

            mode_toggle.on_value_change(on_mode_change)

            with ui.row().classes("w-full justify-end"):
                execute_button = (
                    ui.button(t("tools.execute"), icon="play_arrow")
                    .props("unelevated no-caps")
                    .mark("execute")
                )

        response_card = card("w-full p-5 gap-3").mark("response-panel")
        response_card.set_visibility(False)

        async def execute() -> None:
            try:
                if mode_toggle.value == JSON_MODE:
                    raw = json.loads(json_area.value or "{}")
                    if not isinstance(raw, dict):
                        raise ValueError(t("tools.json_not_object"))
                    arguments = raw
                else:
                    arguments = collect_form()
            except ValueError as error:
                self._show_error(
                    response_card, t("tools.invalid_arguments", error=error), duration_ms=None
                )
                return

            execute_button.disable()
            started = time.perf_counter()
            try:
                async with Client(self._mcp, client_info=EXPLORER_CLIENT) as client:
                    result = await client.call_tool(tool.name, arguments)
            finally:
                execute_button.enable()
            elapsed_ms = int((time.perf_counter() - started) * 1000)

            if result.is_error:
                message = "\n".join(
                    text for block in result.content if (text := getattr(block, "text", ""))
                )
                self._show_error(response_card, message or t("tools.call_failed"), elapsed_ms)
                return

            self._show_success(
                response_card,
                result.structured_content,
                "\n".join(text for block in result.content if (text := getattr(block, "text", ""))),
                elapsed_ms,
            )

        execute_button.on_click(execute)

        with (
            card("w-full p-0 overflow-hidden"),
            ui.expansion(t("tools.schemas"))
            .props("dense")
            .classes("w-full text-slate-700")
            .mark("tool-schemas"),
            ui.column().classes("w-full p-4 gap-3"),
        ):
            ui.label(t("tools.input_schema")).classes(
                "text-xs font-semibold uppercase text-slate-500"
            )
            ui.json_editor(
                {
                    "content": {"text": json.dumps(schema, ensure_ascii=False, indent=2)},
                    **_READ_ONLY_TREE,
                }
            ).classes("w-full")
            if tool.output_schema is not None:
                ui.label(t("tools.output_schema")).classes(
                    "text-xs font-semibold uppercase text-slate-500"
                )
                ui.json_editor(
                    {
                        "content": {
                            "text": json.dumps(tool.output_schema, ensure_ascii=False, indent=2)
                        },
                        **_READ_ONLY_TREE,
                    }
                ).classes("w-full")

    def _argument_field(
        self,
        name: str,
        prop: dict[str, Any],
        *,
        required: bool,
        project_names: list[str],
    ) -> _Field:
        kind, _ = _unwrap_schema(prop)
        default = prop.get("default")
        label = f"{name} *" if required else name
        marker = f"arg-{name}"
        element: Any
        if kind == "boolean":
            element = ui.checkbox(label, value=bool(default)).props("dense").mark(marker)
        elif kind in ("integer", "number"):
            fmt = "%d" if kind == "integer" else None
            element = (
                ui.number(label, value=default, format=fmt)
                .props("outlined dense clearable")
                .classes("w-full")
                .mark(marker)
            )
        elif kind == "json":
            initial = "" if default is None else json.dumps(default, ensure_ascii=False, indent=2)
            element = (
                ui.textarea(label, value=initial, placeholder=t("tools.json_placeholder"))
                .props("outlined rows=3")
                .classes("w-full font-mono text-sm")
                .mark(marker)
            )
        else:
            autocomplete = project_names if name == "project" and project_names else None
            element = (
                ui.input(
                    label,
                    value="" if default is None else str(default),
                    autocomplete=autocomplete,
                )
                .props("outlined dense clearable")
                .classes("w-full")
                .mark(marker)
            )
        return _Field(name, kind, required, default, element)

    def _show_error(self, panel: ui.card, message: str, duration_ms: int | None) -> None:
        panel.clear()
        with panel:
            with ui.row().classes("w-full items-center justify-between"):
                with ui.row().classes("items-center gap-2"):
                    ui.label(t("tools.response")).classes("text-sm font-semibold text-slate-700")
                    ui.badge(t("tools.error"), color="negative").mark("response-status")
                if duration_ms is not None:
                    ui.label(t("tools.duration", milliseconds=duration_ms)).classes(
                        "text-xs text-slate-500 tabular-nums"
                    ).mark("response-duration")
            ui.label(message).classes(
                "w-full whitespace-pre-wrap font-mono text-xs text-red-800 bg-red-50 "
                "border border-red-200 p-3 rounded-lg"
            ).mark("response-error")
        panel.set_visibility(True)

    def _show_success(
        self,
        panel: ui.card,
        structured: dict[str, Any] | None,
        text: str,
        duration_ms: int,
    ) -> None:
        panel.clear()
        with panel:
            with ui.row().classes("w-full items-center justify-between"):
                with ui.row().classes("items-center gap-2"):
                    ui.label(t("tools.response")).classes("text-sm font-semibold text-slate-700")
                    ui.badge(t("tools.ok"), color="positive").mark("response-status")
                ui.label(t("tools.duration", milliseconds=duration_ms)).classes(
                    "text-xs text-slate-500 tabular-nums"
                ).mark("response-duration")
            if structured is not None:
                ui.json_editor(
                    {
                        "content": {"text": json.dumps(structured, ensure_ascii=False, indent=2)},
                        **_READ_ONLY_TREE,
                    }
                ).classes("w-full").mark("response-json")
            elif text:
                ui.label(text).classes(
                    "w-full whitespace-pre-wrap font-mono text-xs text-slate-800 bg-slate-50 "
                    "border border-slate-200 p-3 rounded-lg"
                ).mark("response-text")
        panel.set_visibility(True)
