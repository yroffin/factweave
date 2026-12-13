"""What `core` does when it starts (main.py wiring)."""

from pathlib import Path

import pytest
from nicegui.testing.general import nicegui_reset_globals

from factweave.main import build_app

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_startup_removes_interrupted_project_deletions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    projects = tmp_path / "projects"
    (projects / ".deleted-demo-20261213T000000000000Z" / "files").mkdir(parents=True)
    (projects / "kept" / "files").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)  # no .env from the repository
    monkeypatch.setenv("PROJECTS_DIR", str(projects))
    with nicegui_reset_globals():
        app = build_app()
        async with app.router.lifespan_context(app):
            assert sorted(p.name for p in projects.iterdir()) == ["kept"]
