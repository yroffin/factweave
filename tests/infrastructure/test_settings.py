from pathlib import Path

import pytest

from factweave.infrastructure.settings import Settings


def test_defaults_when_variables_are_unset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # no .env file here
    monkeypatch.delenv("PROJECTS_DIR", raising=False)
    monkeypatch.delenv("INGEST_URL", raising=False)
    settings = Settings()
    assert settings.projects_dir == Path("./projects")
    assert settings.ingest_url == "http://localhost:5001"


def test_environment_variables_override_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PROJECTS_DIR", "/data/projects")
    monkeypatch.setenv("INGEST_URL", "http://ingest:5001")
    settings = Settings()
    assert settings.projects_dir == Path("/data/projects")
    assert settings.ingest_url == "http://ingest:5001"


def test_dotenv_file_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PROJECTS_DIR", raising=False)
    (tmp_path / ".env").write_text("PROJECTS_DIR=/from/dotenv\n")
    assert Settings().projects_dir == Path("/from/dotenv")
