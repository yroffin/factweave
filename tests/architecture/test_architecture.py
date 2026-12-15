"""ADR 0002: checks on the real sources, and proof that each check catches a violation."""

from pathlib import Path

import pytest
from architecture_rules import (
    domain_stdlib_io_imports,
    graph_engine_imports,
    main_imports,
    unexpected_top_level_modules,
)

SRC = Path(__file__).resolve().parents[2] / "src"


def test_sources_only_have_the_three_layers_and_main() -> None:
    assert unexpected_top_level_modules(SRC) == []


def test_domain_imports_no_stdlib_io_module() -> None:
    assert domain_stdlib_io_imports(SRC) == []


def test_only_infrastructure_imports_the_graph_engine() -> None:
    assert graph_engine_imports(SRC) == []


def test_nothing_imports_main() -> None:
    assert main_imports(SRC) == []


@pytest.fixture
def fake_src(tmp_path: Path) -> Path:
    package = tmp_path / "factweave"
    for layer in ("domain", "application", "infrastructure"):
        (package / layer).mkdir(parents=True)
        (package / layer / "__init__.py").write_text("")
    (package / "__init__.py").write_text("")
    (package / "main.py").write_text("")
    return tmp_path


def test_clean_fake_sources_pass(fake_src: Path) -> None:
    assert unexpected_top_level_modules(fake_src) == []
    assert domain_stdlib_io_imports(fake_src) == []
    assert main_imports(fake_src) == []
    assert graph_engine_imports(fake_src) == []


@pytest.mark.parametrize("entry", ["utils.py", "helpers"])
def test_detects_a_top_level_module(fake_src: Path, entry: str) -> None:
    path = fake_src / "factweave" / entry
    if entry.endswith(".py"):
        path.write_text("")
    else:
        path.mkdir()
    assert unexpected_top_level_modules(fake_src) == [entry]


@pytest.mark.parametrize(
    "source",
    [
        "import sqlite3",
        "import urllib.request",
        "from http import client",
        "import socket",
        "from subprocess import run",
    ],
)
def test_detects_stdlib_io_in_domain(fake_src: Path, source: str) -> None:
    (fake_src / "factweave" / "domain" / "bad.py").write_text(source + "\n")
    assert domain_stdlib_io_imports(fake_src) != []


def test_stdlib_io_outside_domain_is_allowed(fake_src: Path) -> None:
    (fake_src / "factweave" / "infrastructure" / "db.py").write_text("import sqlite3\n")
    assert domain_stdlib_io_imports(fake_src) == []


@pytest.mark.parametrize(
    ("layer", "source"),
    [
        ("infrastructure", "import factweave.main"),
        ("infrastructure", "from factweave.main import build_app"),
        ("infrastructure", "from factweave import main"),
        ("application", "from .. import main"),
        ("application", "from ..main import build_app"),
    ],
)
def test_detects_an_import_of_main(fake_src: Path, layer: str, source: str) -> None:
    (fake_src / "factweave" / layer / "bad.py").write_text(source + "\n")
    assert main_imports(fake_src) != []


@pytest.mark.parametrize(
    ("layer", "source"),
    [
        ("domain", "import grafeo"),
        ("application", "from grafeo import GrafeoDB"),
    ],
)
def test_detects_the_graph_engine_outside_infrastructure(
    fake_src: Path, layer: str, source: str
) -> None:
    (fake_src / "factweave" / layer / "bad.py").write_text(source + "\n")
    assert graph_engine_imports(fake_src) != []


def test_the_graph_engine_in_infrastructure_is_allowed(fake_src: Path) -> None:
    (fake_src / "factweave" / "infrastructure" / "graph.py").write_text("import grafeo\n")
    assert graph_engine_imports(fake_src) == []
