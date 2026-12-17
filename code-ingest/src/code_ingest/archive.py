"""Reading a zip archive in memory, with limits (spec: docs/specs/documents.md, Code
archives). Nothing is written to disk."""

import io
import re
import stat
import zipfile
import zlib
from dataclasses import dataclass

from code_ingest.patterns import Selector

MAX_COMPRESSION_RATIO = 100
_BYTES_PER_MB = 1024 * 1024
_CHUNK_BYTES = 64 * 1024
_DRIVE = re.compile(r"^[A-Za-z]:")


class CutError(Exception):
    """The archive or the request is refused; the message says why."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class SourceFile:
    path: str
    """Path inside the archive, the common top folder dropped."""
    language: str
    content: bytes


@dataclass(frozen=True)
class ArchiveFiles:
    files: list[SourceFile]
    """The files selected, in path order."""
    skipped_count: int
    """Folders, symbolic links and files not selected."""


def _is_unsafe(name: str) -> bool:
    return (
        name.startswith("/")
        or "\\" in name
        or _DRIVE.match(name) is not None
        or ".." in name.split("/")
    )


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def _top_folder(infos: list[zipfile.ZipInfo]) -> str | None:
    """The first segment shared by every entry, when every file sits below it."""
    names = [info.filename for info in infos]
    if not names:
        return None
    first = names[0].split("/", 1)[0]
    for info in infos:
        name = info.filename
        if info.is_dir() and name.rstrip("/") == first:
            continue
        if not name.startswith(first + "/"):
            return None
    return first


class _Budget:
    """Uncompressed bytes left for the whole archive."""

    def __init__(self, max_mb: int) -> None:
        self.max_mb = max_mb
        self.left = max_mb * _BYTES_PER_MB


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo, budget: _Budget) -> bytes:
    """The entry's bytes, counted while reading: its headers are never trusted."""
    ratio_limit = MAX_COMPRESSION_RATIO * max(info.compress_size, 1)
    chunks: list[bytes] = []
    size = 0
    with archive.open(info) as entry:
        while chunk := entry.read(_CHUNK_BYTES):
            size += len(chunk)
            budget.left -= len(chunk)
            if budget.left < 0:
                raise CutError(f"Archive larger than {budget.max_mb} MB once uncompressed")
            if size > ratio_limit:
                raise CutError(f"Suspicious compression ratio: {info.filename}")
            chunks.append(chunk)
    return b"".join(chunks)


def read_archive(data: bytes, selector: Selector, max_files: int, max_mb: int) -> ArchiveFiles:
    """The files of the archive the selector picks. Raises CutError."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError) as error:
        raise CutError(f"Cannot read archive: {error}") from error
    with archive:
        infos = archive.infolist()
        if len(infos) > max_files:
            raise CutError(f"Archive holds more than {max_files} files")
        for info in infos:
            if _is_unsafe(info.filename):
                raise CutError(f"Unsafe path in archive: {info.filename}")
            if info.flag_bits & 0x1:
                raise CutError(f"Cannot read archive: {info.filename} is encrypted")
        top = _top_folder(infos)
        selected: list[tuple[str, str, zipfile.ZipInfo]] = []
        skipped = 0
        for info in infos:
            path = info.filename.removeprefix(f"{top}/") if top else info.filename
            language = None
            if not info.is_dir() and not _is_symlink(info) and path:
                language = selector.language(path)
            if language is None:
                skipped += 0 if top and info.filename.rstrip("/") == top else 1
                continue
            selected.append((path, language, info))
        if not selected:
            raise CutError("No file in archive matches the profile code sources")
        budget = _Budget(max_mb)
        files: list[SourceFile] = []
        for path, language, info in sorted(selected, key=lambda item: item[0]):
            try:
                content = _read(archive, info, budget)
            except (
                zipfile.BadZipFile,
                zlib.error,
                OSError,
                EOFError,
                RuntimeError,
                NotImplementedError,
            ) as error:
                raise CutError(f"Cannot read archive: {error}") from error
            files.append(SourceFile(path, language, content))
    return ArchiveFiles(files, skipped)
