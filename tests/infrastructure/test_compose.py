"""docker-compose.yml serves the profiles from the host (spec: configuration.md)."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_core_mounts_the_profiles_read_only_where_the_image_reads_them() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert "./profiles:/app/profiles:ro" in compose["services"]["core"]["volumes"]
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "PROFILES_DIR=/app/profiles" in dockerfile
    assert "COPY profiles/ profiles/" in dockerfile  # a copy for runs without the mount


def test_code_ingest_is_built_from_its_folder_without_volume() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    service = compose["services"]["code-ingest"]
    assert service["build"] == "./code-ingest"
    assert "volumes" not in service  # stateless (ADR 0013)
    core = compose["services"]["core"]
    assert core["environment"]["CODE_INGEST_URL"] == "http://code-ingest:5002"
    assert (ROOT / "code-ingest" / "Dockerfile").is_file()
