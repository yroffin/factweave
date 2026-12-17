"""French and English UI (spec: ui.md, Language; ADR 0011)."""

import ast
import json
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from conftest import UiWorld
from nicegui import ui
from nicegui.testing import User, user_simulation
from test_facts_page import DEMO, badge, fact_ids, seed, texts, until
from test_project_page import demo_project, upload, wait_for

from factweave.application.progress import ImportStage
from factweave.application.reading import InvalidArgumentError
from factweave.domain.checks import Severity
from factweave.domain.documents import (
    DocumentAlreadyExistsError,
    DocumentFileName,
    DocumentStatus,
)
from factweave.domain.facts import Agreement, FactStatus
from factweave.domain.graph import (
    EXAMPLE_QUERIES,
    GraphQueryError,
    GraphReadOnlyError,
    GraphRebuildError,
)
from factweave.domain.review import ReviewDecision, ReviewedItem, ReviewNotAllowedError
from factweave.domain.review import reviewed_status as review
from factweave.infrastructure.web import i18n
from factweave.infrastructure.web.i18n import (
    CATALOGUE_DIR,
    DEFAULT_LANGUAGE,
    TRANSLATOR,
    CatalogueError,
    Language,
    Plural,
    Translator,
    error_text,
    placeholders,
)
from factweave.infrastructure.web.overview_page import StepState
from factweave.infrastructure.web.project_header import Tab

pytestmark = pytest.mark.anyio

MakeUi = Callable[..., UiWorld]
WEB = Path(i18n.__file__).parent.parent
DYNAMIC_FAMILIES = (
    "status.",
    "severity.",
    "agreement.",
    "language.",
    "progress.",
    "graph.example_",
    "overview.state_",
    "header.tab_",
)


@pytest.fixture
def french(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo the English of the UI tests: French, the real default."""
    monkeypatch.setattr(TRANSLATOR, "default", Language.FR)


def raw_catalogue(language: Language) -> dict[str, object]:
    content: dict[str, object] = json.loads((CATALOGUE_DIR / f"{language}.json").read_text())
    return content


def strings_in_pages() -> Iterator[tuple[str, ast.expr]]:
    """Every string constant of the web pages, with the call it is the first argument
    of (`t`, `tn`) when it is one."""
    for path in WEB.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("t", "tn")
                and node.args
            ):
                yield node.func.id, node.args[0]
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                yield "", node


# Criterion 1: French by default.


def test_french_is_the_default_language() -> None:
    assert DEFAULT_LANGUAGE is Language.FR
    assert Translator.load().default is Language.FR


async def test_pages_open_in_french(make_ui: MakeUi, french: None) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/")
        await user.should_see("Projets")
        await user.should_see("Créer", marker="create")
        [select] = user.find(marker="language").elements
        assert isinstance(select, ui.select)
        assert select.value == "fr"
        assert select.options == {"fr": "Français", "en": "English"}


# Criteria 2, 3 and 4: the combo box, per client, not remembered.


def choose(user: User, language: str) -> None:
    [select] = user.find(marker="language").elements
    assert isinstance(select, ui.select)
    select.set_value(language)


async def test_choosing_a_language_redraws_the_page_in_place(make_ui: MakeUi, french: None) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/facts")
        await user.should_see("Relecture", marker="review-title")
        choose(user, "en")
        await user.should_see("Review", marker="review-title")
        await user.should_not_see("Relecture")
        assert user.back_history == ["/projects/demo/facts"]
        choose(user, "fr")
        await user.should_see("Relecture", marker="review-title")


async def test_a_reload_shows_french_again(make_ui: MakeUi, french: None) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/facts")
        choose(user, "en")
        await user.should_see("Review", marker="review-title")
        await user.open("/projects/demo/facts")
        await user.should_see("Relecture", marker="review-title")


async def test_two_clients_do_not_share_the_language(make_ui: MakeUi, french: None) -> None:
    world = make_ui()
    async with user_simulation(root=world.shell.render) as first:
        await first.open("/")
        choose(first, "en")
        await first.should_see("Projects")
        second = User(first.http_client)
        await second.open("/")
        await second.should_see("Projets")
        assert first.client is not None
        assert first.client.storage[i18n.LANGUAGE_KEY] == "en"


# Criteria 5 and 6: catalogue checks.


def test_both_catalogues_hold_the_same_keys_placeholders_and_plurals() -> None:
    english = TRANSLATOR.keys(Language.EN)
    assert english == TRANSLATOR.keys(Language.FR)
    for key in english:
        en, fr = TRANSLATOR.entry(Language.EN, key), TRANSLATOR.entry(Language.FR, key)
        assert en is not None
        assert fr is not None
        assert isinstance(en, Plural) == isinstance(fr, Plural), key
        assert placeholders(en) == placeholders(fr), key


def test_every_value_formats_with_its_placeholders() -> None:
    for language in Language:
        for key in TRANSLATOR.keys(language):
            entry = TRANSLATOR.entry(language, key)
            assert entry is not None
            if isinstance(entry, Plural):
                params = {name: "x" for name in placeholders(entry) - {"count"}}
                assert TRANSLATOR.plural(language, key, 2, **params)
            else:
                params = {name: "x" for name in placeholders(entry)}
                assert TRANSLATOR.text(language, key, **params)


def test_every_key_the_pages_use_exists_and_every_key_is_used() -> None:
    keys = TRANSLATOR.keys()
    used: set[str] = set()
    for function, node in strings_in_pages():
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if function:
                assert node.value in keys, f"{function}({node.value!r}) has no catalogue key"
            if node.value in keys:
                used.add(node.value)
        elif function and isinstance(node, ast.JoinedStr):
            first = node.values[0]
            assert isinstance(first, ast.Constant)
            assert str(first.value).startswith(DYNAMIC_FAMILIES), ast.unparse(node)
    unused = {
        key
        for key in keys - used
        if not key.startswith(DYNAMIC_FAMILIES) and not key.startswith("errors.")
    }
    assert unused == set()


def test_the_dynamic_key_families_match_their_values() -> None:
    keys = TRANSLATOR.keys()

    def family(prefix: str) -> set[str]:
        return {key.removeprefix(prefix) for key in keys if key.startswith(prefix)}

    assert family("status.") == {s.value for s in FactStatus} | {s.value for s in DocumentStatus}
    assert family("severity.") == {s.value for s in Severity}
    assert family("agreement.") == {a.value for a in Agreement}
    assert family("language.") == {language.value for language in Language} | {"label"}
    assert {s.value for s in ImportStage} <= family("progress.")
    assert family("graph.example_") == {str(n) for n in range(1, len(EXAMPLE_QUERIES) + 1)}
    assert family("overview.state_") == {state.value for state in StepState}
    assert family("header.tab_") == {tab.value for tab in Tab}


@pytest.fixture
def catalogues(tmp_path: Path) -> Path:
    for language in Language:
        shutil.copy(CATALOGUE_DIR / f"{language}.json", tmp_path / f"{language}.json")
    return tmp_path


def write_french(directory: Path, change: Callable[[dict[str, object]], None]) -> None:
    content = raw_catalogue(Language.FR)
    change(content)
    (directory / "fr.json").write_text(json.dumps(content, ensure_ascii=False))


def test_a_malformed_catalogue_stops_startup(catalogues: Path) -> None:
    (catalogues / "fr.json").write_text('{"home": ')
    with pytest.raises(CatalogueError, match=r"fr\.json"):
        Translator.load(catalogues)


def test_a_french_key_unknown_in_english_stops_startup(catalogues: Path) -> None:
    write_french(catalogues, lambda content: content.update({"extra": "en trop"}))
    with pytest.raises(CatalogueError, match=r"fr\.json: extra: not in en\.json"):
        Translator.load(catalogues)


def test_other_placeholders_stop_startup(catalogues: Path) -> None:
    def rename(content: dict[str, object]) -> None:
        home = content["home"]
        assert isinstance(home, dict)
        home["created"] = "Projet {nom} créé"

    write_french(catalogues, rename)
    with pytest.raises(CatalogueError, match=r"fr\.json: home\.created: placeholders"):
        Translator.load(catalogues)


def test_a_missing_french_key_shows_the_english_text(catalogues: Path) -> None:
    def remove(content: dict[str, object]) -> None:
        home = content["home"]
        assert isinstance(home, dict)
        del home["create"]

    write_french(catalogues, remove)
    loaded = Translator.load(catalogues)
    assert loaded.text(Language.FR, "home.create") == "Create"
    assert loaded.text(Language.FR, "home.title") == "Projets"
    assert loaded.text(Language.FR, "no.such.key") == "no.such.key"


# Criterion 7: plurals.


@pytest.mark.parametrize(
    ("count", "french", "english"),
    [(0, "0 alerte", "0 alerts"), (1, "1 alerte", "1 alert"), (2, "2 alertes", "2 alerts")],
)
def test_plurals(count: int, french: str, english: str) -> None:
    assert TRANSLATOR.plural(Language.FR, "counts.alerts", count) == french
    assert TRANSLATOR.plural(Language.EN, "counts.alerts", count) == english


# Criterion 8: statuses and severities translated, markers kept.


async def test_statuses_and_severities_are_translated(make_ui: MakeUi, french: None) -> None:
    world = make_ui()
    vigy = seed(world)
    price = vigy.entities["price"]
    [label] = fact_ids(world, price, "label")
    world.review.execute(DEMO, label, ReviewDecision.VALIDATE, None)
    world.run_checks.execute(DEMO)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/facts")
        await user.should_see("Relecture", marker="review-title")
        [show] = user.find(marker="status-filter").elements
        assert isinstance(show, ui.select)
        assert list(show.options.values()) == ["À relire", "Validés", "Rejetés", "Tout"]
        show.set_value("")
        await until(lambda: badge(user, f"entity-status entity-{price}") == "validé", user)
        await user.open("/projects/demo/alerts")
        await user.should_see("Alertes de demo")
        assert texts(user, "severity-warning") == ["avertissement (1)"]
        [severity] = user.find(marker="alert-severity").elements
        assert isinstance(severity, ui.badge)
        assert severity.text == "avertissement"


# Criteria 9, 10 and 13: errors.


def test_errors_are_translated_and_keep_their_english_message(french: None) -> None:
    def refused(current: FactStatus, decision: ReviewDecision) -> ReviewNotAllowedError:
        with pytest.raises(ReviewNotAllowedError) as caught:
            review(ReviewedItem.FACT, 3, current, decision)
        return caught.value

    cases: list[tuple[Exception, str, str]] = [
        (
            DocumentAlreadyExistsError(DocumentFileName("x.pdf")),
            "Document x.pdf already exists",
            "Le document x.pdf existe déjà",
        ),
        (
            refused(FactStatus.PROPOSED, ReviewDecision.UNDO),
            "Fact 3 is proposed: nothing to undo",
            "Le fait 3 est proposé : rien à annuler",
        ),
        (
            refused(FactStatus.VALIDATED, ReviewDecision.REJECT),
            "Fact 3 is validated: undo it first",
            "Le fait 3 est validé : annulez d'abord",
        ),
        (
            InvalidArgumentError.empty("query"),
            "query: must not be empty",
            "query : ne doit pas être vide",
        ),
        (
            InvalidArgumentError.out_of_range("limit", 1, 500, 900),
            "limit: must be between 1 and 500, got 900",
            "limit : doit être entre 1 et 500, reçu 900",
        ),
        (
            GraphReadOnlyError(),
            "graph_query is read-only",
            "Le graphe est en lecture seule : les écritures sont refusées",
        ),
        (
            GraphQueryError("GRAFEO-Q001: syntax error"),
            "GRAFEO-Q001: syntax error",
            "Requête refusée par le moteur de graphe : GRAFEO-Q001: syntax error",
        ),
        (
            GraphRebuildError("disk full"),
            "Graph rebuild failed: disk full",
            "Échec de la reconstruction du graphe : disk full",
        ),
    ]
    for error, english, french_text in cases:
        assert str(error) == english
        assert error_text(error) == french_text


def test_an_unknown_error_shows_its_english_message(french: None) -> None:
    assert error_text(RuntimeError("boom")) == "boom"
    assert error_text(InvalidArgumentError("offset", "must be 0 or more, got -1")) == (
        "offset: must be 0 or more, got -1"
    )


def test_every_error_a_page_catches_has_a_catalogue_key() -> None:
    caught: set[str] = set()
    for path in WEB.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                ("factweave.domain", "factweave.application")
            ):
                caught |= {alias.name for alias in node.names if alias.name.endswith("Error")}
    assert caught
    keys = TRANSLATOR.keys()
    missing = {
        name
        for name in caught
        if f"errors.{name}" not in keys and not any(k.startswith(f"errors.{name}.") for k in keys)
    }
    assert missing == set()


async def test_errors_shown_in_french_in_the_pages(make_ui: MakeUi, french: None) -> None:
    world = make_ui()
    demo_project(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/documents")
        await upload(user, "sample.pdf", b"first")
        await wait_for(user, "importé", marker="status-imported")
        await upload(user, "sample.pdf", b"second")
        await wait_for(user, "Le document sample.pdf existe déjà", marker="upload-error")


async def test_graph_query_errors_in_french(make_ui: MakeUi, french: None) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/graph")
        await user.should_see("Graphe de demo")
        await until(lambda: "nœuds" in texts(user, "graph-info")[0], user)
        [box] = user.find(marker="graph-query").elements
        assert isinstance(box, ui.textarea)
        for query, message in (
            ("", "query : ne doit pas être vide"),
            ("CREATE (:X)", "Le graphe est en lecture seule : les écritures sont refusées"),
            ("MATCH (n RETURN n", "Requête refusée par le moteur de graphe : GRAFEO-"),
        ):
            box.set_value(query)
            user.find(marker="run-query").click()
            await user.should_see(message, marker="query-error")


# Change 0011, criterion 25: the new texts, French by default.


async def test_the_new_pages_open_in_french(make_ui: MakeUi, french: None) -> None:
    world = make_ui()
    vigy = seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo")
        await user.should_see("Importer les documents")
        await user.should_see("Les faire analyser par votre assistant IA")
        await user.should_see("0 sur 18 relus", marker="reviewed-count")
        tabs = {e.text for e in user.find(marker="tab").elements if isinstance(e, ui.link)}
        assert tabs == {"Vue d'ensemble", "Documents", "À relire (6)", "Alertes", "Graphe"}
        await user.open("/projects/demo/documents")
        await user.should_see(
            "Déposez vos documents ici (PDF, Word, HTML…) ou cliquez pour les choisir"
        )
        await until(lambda: texts(user, "fragment-count") == ["2 passages"] * 2, user)
        await user.open("/projects/demo/facts")
        await user.should_see("Relecture", marker="review-title")
        await user.should_see("Constats", marker="type-name")
        await user.should_see("Confirmer le constat")
        await user.open("/projects/demo/graph")
        await user.should_see("Cliquez sur un élément pour voir ses liens", marker="graph-hint")
        await user.should_see("Revenir aux constats", marker="show-findings")
        assert vigy.run_id


# Criterion 11: what is stored stays as stored.


async def test_profile_identifiers_and_stored_texts_stay_in_english(
    make_ui: MakeUi, french: None
) -> None:
    world = make_ui()
    seed(world)
    [alert] = world.run_checks.execute(DEMO).page.alerts
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/facts")
        await user.should_see("Relecture", marker="review-title")
        types = {
            e.text for e in user.find(marker="entity-type").elements if isinstance(e, ui.badge)
        }
        assert "consultation" in types
        await user.open("/projects/demo/alerts")
        await user.should_see(alert.message, marker="alert-message")
        assert texts(user, "alert-check") == [alert.check_id]


# Criterion 12: Graph examples.


async def test_graph_examples_have_french_titles_and_the_same_queries(
    make_ui: MakeUi, french: None
) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/graph")
        await user.should_see("Graphe de demo")
        await user.should_see("Éléments de mission en désaccord", marker="example-1")
        user.find(marker="example-1").click()
        [box] = user.find(marker="graph-query").elements
        assert isinstance(box, ui.textarea)
        assert box.value == EXAMPLE_QUERIES[0].query


async def test_graph_layout_controls_in_french(make_ui: MakeUi, french: None) -> None:
    world = make_ui()
    seed(world)
    async with user_simulation(root=world.shell.render) as user:
        await user.open("/projects/demo/graph")
        await user.should_see("Disposition")
        await user.should_see("Espacement")
        await user.should_see("100 %", marker="graph-spacing-value")
        [layout] = user.find(marker="graph-layout").elements
        assert isinstance(layout, ui.select)
        assert layout.options == {"force": "Force", "hierarchical": "Hiérarchique"}
        layout.set_value("hierarchical")
        [direction] = user.find(marker="graph-direction").elements
        assert isinstance(direction, ui.select)
        assert direction.props["label"] == "Sens"
        assert direction.options == {
            "left_to_right": "De gauche à droite",
            "top_to_bottom": "De haut en bas",
        }
