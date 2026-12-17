"""The profile of a project in its header, and the read-only profile view
(spec: docs/specs/ui.md)."""

from nicegui import ui

from factweave.application.profiles import ListProfiles, ProfileDetails, ReadProfileDetails
from factweave.application.projects import ReadProjectProfile
from factweave.domain.profiles import AttributeSpec, ProfileNotFoundError
from factweave.domain.projects import ProjectName
from factweave.infrastructure.web.i18n import error_text, t, tn
from factweave.infrastructure.web.theme import back_link, card, page_column


def profile_choice(list_profiles: ListProfiles, value: str | None = None) -> ui.select:
    """A select of the loaded profiles, each shown with its description."""
    options = {p.name: f"{p.name} — {p.description}" for p in list_profiles.execute()}
    return (
        ui.select(options, label=t("profile.select"), value=value)
        .props("outlined dense")
        .mark("profile-select")
    )


def profile_badge(read_project_profile: ReadProjectProfile, project: ProjectName) -> None:
    """The profile of the project, linking to its view, or `No profile yet`."""
    binding = read_project_profile.execute(project).binding
    with ui.row().classes("items-center gap-1.5 text-sm text-slate-500"):
        ui.icon("schema", size="xs").classes("text-slate-400")
        ui.label(t("profile.label"))
        if binding is None:
            ui.label(t("profile.none")).classes("text-amber-700 font-medium").mark(
                "project-profile-none"
            )
        else:
            ui.link(f"{binding.name} v{binding.version}", f"/profiles/{binding.name}").classes(
                "font-medium text-indigo-600 hover:text-indigo-800 no-underline"
            ).mark("project-profile")


def _section_title(text: str) -> None:
    ui.label(text).classes("text-sm font-semibold text-slate-700")


def _attribute_type(spec: AttributeSpec) -> str:
    kind = spec.kind.value
    if spec.vocab is not None:
        kind += f" ({spec.vocab})"
    if spec.many:
        kind += ", many"
    return kind


class ProfilePage:
    """Renders /profiles/<name>, read only; one instance serves every client."""

    def __init__(self, read_profile: ReadProfileDetails) -> None:
        self._read_profile = read_profile

    def render(self, name: str) -> None:
        with page_column("max-w-5xl"):
            back_link(t("common.back_to_projects"), "/")
            try:
                details = self._read_profile.execute(name)
            except ProfileNotFoundError as error:
                with card("w-full p-6"):
                    ui.label(error_text(error)).classes("text-negative").mark("not-found")
                return
            self._body(details)

    def _body(self, details: ProfileDetails) -> None:
        profile = details.profile
        with ui.column().classes("gap-1"):
            ui.label(f"{profile.name} v{profile.version}").classes(
                "text-2xl font-semibold tracking-tight text-slate-900"
            ).mark("profile-title")
            ui.label(profile.description).classes("text-sm text-slate-500")

        with card("w-full p-5 gap-2").mark("profile-method"):
            _section_title(t("profile.method"))
            if not profile.method:
                ui.label(t("profile.no_method")).classes("text-sm text-slate-500")
            with ui.element("ol").classes("list-decimal pl-5 text-sm text-slate-700 space-y-1"):
                for rule in profile.method:
                    with ui.element("li"):
                        ui.label(rule)

        sources = profile.code_sources
        if sources is not None:
            with card("w-full p-5 gap-2").mark("profile-code-sources"):
                _section_title(t("profile.code_sources"))
                with ui.row().classes("w-full gap-8 items-start"):
                    with ui.column().classes("gap-1"):
                        ui.label(t("profile.code_include")).classes(
                            "text-xs font-semibold uppercase tracking-wider text-slate-400"
                        )
                        for source_rule in sources.include:
                            ui.label(f"{source_rule.pattern} → {source_rule.language}").classes(
                                "font-mono text-xs text-slate-700"
                            ).mark("code-include")
                    if sources.exclude:
                        with ui.column().classes("gap-1"):
                            ui.label(t("profile.code_exclude")).classes(
                                "text-xs font-semibold uppercase tracking-wider text-slate-400"
                            )
                            for pattern in sources.exclude:
                                ui.label(pattern).classes("font-mono text-xs text-slate-700").mark(
                                    "code-exclude"
                                )

        with card("w-full p-5 gap-3").mark("profile-entity-types"):
            _section_title(tn("profile.entity_types", len(profile.entity_types)))
            for entity in profile.entity_types:
                with ui.column().classes("w-full gap-1").mark("profile-entity-type"):
                    ui.label(entity.name).classes("font-mono text-sm font-semibold")
                    if entity.description:
                        ui.label(entity.description).classes("text-xs text-slate-500")
                    rows = [
                        {
                            "attribute": spec.name,
                            "type": _attribute_type(spec),
                            "required": "✓" if spec.required else "",
                        }
                        for spec in entity.attributes
                    ]
                    ui.table(
                        columns=[
                            {
                                "name": "attribute",
                                "label": t("profile.attribute"),
                                "field": "attribute",
                                "align": "left",
                            },
                            {
                                "name": "type",
                                "label": t("profile.type"),
                                "field": "type",
                                "align": "left",
                            },
                            {
                                "name": "required",
                                "label": t("profile.required"),
                                "field": "required",
                                "align": "center",
                            },
                        ],
                        rows=rows,
                        row_key="attribute",
                    ).props("flat dense bordered hide-bottom").classes("w-full text-xs")

        with card("w-full p-5 gap-2").mark("profile-relation-types"):
            _section_title(tn("profile.relation_types", len(profile.relation_types)))
            for relation in profile.relation_types:
                ui.label(
                    f"{' | '.join(relation.sources)} —{relation.name}→ {relation.target}"
                ).classes("font-mono text-xs text-slate-700")

        with card("w-full p-5 gap-2").mark("profile-checks"):
            _section_title(tn("profile.checks", len(details.checks)))
            for status in details.checks:
                with ui.row().classes("w-full items-start gap-3 no-wrap"):
                    ui.label(status.check.id).classes("font-mono text-xs font-semibold w-64")
                    ui.label(t(f"severity.{status.check.severity}")).classes(
                        "text-xs text-slate-500 w-16"
                    )
                    ui.label(status.check.description).classes("text-xs text-slate-700 grow")
                    if status.implemented:
                        ui.label(t("profile.implemented")).classes(
                            "text-xs font-medium text-emerald-700"
                        ).mark(f"check-implemented-{status.check.id}")
                    else:
                        ui.label(t("profile.not_implemented")).classes(
                            "text-xs font-medium text-slate-400"
                        ).mark(f"check-not-implemented-{status.check.id}")
