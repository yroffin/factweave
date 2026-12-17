"""Settings read from environment variables (spec: docs/specs/configuration.md)."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration of core. Every variable is listed in .env.example."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    projects_dir: Path = Path("./projects")
    profiles_dir: Path = Path("./profiles")
    ingest_url: str = "http://localhost:5001"
    code_ingest_url: str = "http://localhost:5002"
    max_archive_files: int = Field(default=20000, gt=0)
    max_archive_mb: int = Field(default=500, gt=0)
    max_upload_mb: int = Field(default=100, gt=0)
    import_timeout_min: int = Field(default=30, gt=0)
