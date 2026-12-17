"""Cutting a code archive into fragments (spec: docs/specs/documents.md, Code archives)."""

from dataclasses import dataclass

from code_ingest.archive import CutError, read_archive
from code_ingest.fragments import CodeFragment
from code_ingest.languages import LANGUAGES
from code_ingest.patterns import IncludeRule, Selector


@dataclass(frozen=True)
class CutOptions:
    include: list[IncludeRule]
    exclude: list[str]
    max_files: int
    max_mb: int


@dataclass(frozen=True)
class ArchiveCut:
    fragments: list[CodeFragment]
    file_count: int
    """Files cut."""
    error_count: int
    """Files with a syntax error or bytes that could not be decoded."""
    skipped_count: int
    """Entries not read: folders, symbolic links, files not selected."""


def known_languages() -> list[str]:
    return sorted(LANGUAGES)


def cut_archive(data: bytes, options: CutOptions) -> ArchiveCut:
    """Raises CutError when the request or the archive is refused."""
    for rule in options.include:
        if rule.language not in LANGUAGES:
            raise CutError(
                f"Unknown language: {rule.language}; known: {', '.join(known_languages())}"
            )
    archive = read_archive(
        data, Selector(options.include, options.exclude), options.max_files, options.max_mb
    )
    fragments: list[CodeFragment] = []
    errors = 0
    for source_file in archive.files:
        cut = LANGUAGES[source_file.language].cut_file(source_file.path, source_file.content)
        fragments.extend(cut.fragments)
        errors += cut.has_error
    return ArchiveCut(fragments, len(archive.files), errors, archive.skipped_count)
