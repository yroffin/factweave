"""What `core` does when it starts (main.py wiring)."""

from pathlib import Path

import pytest
from nicegui.testing.general import nicegui_reset_globals

from factweave.infrastructure.yaml_profiles import ProfileLoadError
from factweave.main import build_app

PROFILES = Path(__file__).resolve().parents[2] / "profiles"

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
    monkeypatch.setenv("PROFILES_DIR", str(PROFILES))
    with nicegui_reset_globals():
        app = build_app()
        async with app.router.lifespan_context(app):
            assert sorted(p.name for p in projects.iterdir()) == ["kept"]


def test_startup_refuses_a_broken_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    broken = profiles / "tender.yaml"
    broken.write_text(
        (PROFILES / "tender.yaml")
        .read_text()
        .replace("number: {type: string, required: true}", "number: {type: strng}")
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("PROFILES_DIR", str(profiles))
    with nicegui_reset_globals(), pytest.raises(ProfileLoadError) as raised:
        build_app()
    assert str(broken) in str(raised.value)
    assert "entity_types.lot.attributes.number.type" in str(raised.value)
