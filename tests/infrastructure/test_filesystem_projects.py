from pathlib import Path

import pytest

from factweave.domain.projects import ProjectAlreadyExistsError, ProjectName
from factweave.infrastructure.filesystem_projects import FileSystemProjectRepository


def test_create_makes_the_files_folder(tmp_path: Path) -> None:
    FileSystemProjectRepository(tmp_path).create(ProjectName("demo"))
    assert (tmp_path / "demo" / "files").is_dir()


def test_list_returns_sub_folders_and_ignores_files(tmp_path: Path) -> None:
    (tmp_path / "beta").mkdir()
    (tmp_path / "alpha").mkdir()
    (tmp_path / "notes.txt").write_text("not a project")
    names = FileSystemProjectRepository(tmp_path).list_names()
    assert sorted(str(n) for n in names) == ["alpha", "beta"]


def test_list_ignores_folders_with_invalid_names(tmp_path: Path) -> None:
    (tmp_path / "Not_A_Project").mkdir()
    (tmp_path / ".hidden").mkdir()
    assert FileSystemProjectRepository(tmp_path).list_names() == []


def test_list_creates_a_missing_root(tmp_path: Path) -> None:
    root = tmp_path / "missing"
    assert FileSystemProjectRepository(root).list_names() == []
    assert root.is_dir()


def test_exists(tmp_path: Path) -> None:
    repository = FileSystemProjectRepository(tmp_path)
    assert not repository.exists(ProjectName("demo"))
    repository.create(ProjectName("demo"))
    assert repository.exists(ProjectName("demo"))


def test_create_refuses_an_existing_project_and_keeps_its_content(tmp_path: Path) -> None:
    repository = FileSystemProjectRepository(tmp_path)
    repository.create(ProjectName("demo"))
    (tmp_path / "demo" / "files" / "doc.pdf").write_bytes(b"%PDF")
    with pytest.raises(ProjectAlreadyExistsError):
        repository.create(ProjectName("demo"))
    assert (tmp_path / "demo" / "files" / "doc.pdf").read_bytes() == b"%PDF"
