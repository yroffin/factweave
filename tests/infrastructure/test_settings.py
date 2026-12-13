from pathlib import Path

import pytest
from pydantic import ValidationError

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


def test_max_upload_mb_defaults_to_100(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MAX_UPLOAD_MB", raising=False)
    assert Settings().max_upload_mb == 100


@pytest.mark.parametrize("value", ["0", "-5", "lots"])
def test_invalid_max_upload_mb_stops_startup_naming_the_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MAX_UPLOAD_MB", value)
    with pytest.raises(ValidationError, match="max_upload_mb"):
        Settings()


def test_import_timeout_defaults_to_30_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("IMPORT_TIMEOUT_MIN", raising=False)
    assert Settings().import_timeout_min == 30


def test_import_timeout_is_read_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IMPORT_TIMEOUT_MIN", "45")
    assert Settings().import_timeout_min == 45


@pytest.mark.parametrize("value", ["0", "-5", "lots"])
def test_invalid_import_timeout_stops_startup_naming_the_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("IMPORT_TIMEOUT_MIN", value)
    with pytest.raises(ValidationError, match="import_timeout_min"):
        Settings()


def test_profiles_dir_defaults_and_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PROFILES_DIR", raising=False)
    assert Settings().profiles_dir == Path("./profiles")
    monkeypatch.setenv("PROFILES_DIR", "/app/profiles")
    assert Settings().profiles_dir == Path("/app/profiles")
