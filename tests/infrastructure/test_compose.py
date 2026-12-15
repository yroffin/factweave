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
