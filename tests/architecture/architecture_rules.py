"""Architecture rules of ADR 0002 that import-linter cannot check.

Sources are parsed with `ast`: the code under test is never imported.
"""

import ast
from collections.abc import Iterator
from pathlib import Path

ALLOWED_TOP_LEVEL = {"domain", "application", "infrastructure", "main"}
FORBIDDEN_DOMAIN_STDLIB = {"sqlite3", "urllib", "http", "socket", "subprocess"}
MAIN_MODULE = "factweave.main"


def _module_name(path: Path, src: Path) -> str:
    parts = list(path.relative_to(src).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _imported_modules(path: Path, src: Path) -> Iterator[str]:
    """Absolute names of the modules imported by a source file."""
    module = _module_name(path, src)
    is_package = path.name == "__init__.py"
    package_parts = module.split(".") if is_package else module.split(".")[:-1]
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = package_parts[: len(package_parts) - node.level + 1]
                base = ".".join([*base_parts, *([node.module] if node.module else [])])
            else:
                base = node.module or ""
            yield base
            for alias in node.names:
                yield f"{base}.{alias.name}"


def _python_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def unexpected_top_level_modules(src: Path) -> list[str]:
    """Top-level modules of `factweave` other than the three layers and main."""
    package = src / "factweave"
    found = []
    for entry in package.iterdir():
        if entry.name in {"__init__.py", "__pycache__", "py.typed"}:
            continue
        name = entry.stem if entry.suffix == ".py" else entry.name
        if name not in ALLOWED_TOP_LEVEL:
            found.append(entry.name)
    return sorted(found)


def domain_stdlib_io_imports(src: Path) -> list[str]:
    """`file: module` for every stdlib I/O import in the domain."""
    violations = []
    for path in _python_files(src / "factweave" / "domain"):
        for name in _imported_modules(path, src):
            if name.split(".")[0] in FORBIDDEN_DOMAIN_STDLIB:
                violations.append(f"{path.relative_to(src)}: {name}")
    return sorted(set(violations))


def main_imports(src: Path) -> list[str]:
    """`file: module` for every import of factweave.main."""
    violations = []
    for path in _python_files(src / "factweave"):
        for name in _imported_modules(path, src):
            if name == MAIN_MODULE or name.startswith(MAIN_MODULE + "."):
                violations.append(f"{path.relative_to(src)}: {name}")
    return sorted(set(violations))


GRAPH_ENGINE = "grafeo"
"""Imported in infrastructure only (ADR 0010): domain and application use GraphStore."""


def graph_engine_imports(src: Path) -> list[str]:
    """`file: module` for every import of grafeo in the domain or the application."""
    violations = []
    for layer in ("domain", "application"):
        for path in _python_files(src / "factweave" / layer):
            for name in _imported_modules(path, src):
                if name.split(".")[0] == GRAPH_ENGINE:
                    violations.append(f"{path.relative_to(src)}: {name}")
    return sorted(set(violations))
