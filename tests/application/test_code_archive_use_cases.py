"""Uploading and importing code archives (spec: docs/specs/documents.md, Code archives)."""

from dataclasses import replace

import pytest
from fakes import (
    FakeCodeCutter,
    FakeConverter,
    FixedClock,
    InMemoryDocumentFiles,
    InMemoryDocumentStore,
    InMemoryFactStore,
    InMemoryProfileRepository,
    InMemoryProjectRepository,
    ManualClock,
    sample_profile,
)

from factweave.application.documents import (
    CODE_INGEST_UNAVAILABLE_MESSAGE,
    DeleteDocument,
    ImportDocument,
    ReadProjectCodeSources,
    ReimportDocument,
    UploadDocument,
)
from factweave.application.progress import ImportProgressBoard, ImportStage
from factweave.domain.documents import (
    ArchiveCounts,
    CodeLocation,
    CodeSources,
    ConversionFailedError,
    ConverterUnavailableError,
    DocumentFileName,
    DocumentStatus,
    FileTooLargeError,
    Fragment,
    Importer,
    NotACodeArchiveError,
    SourceRule,
)
from factweave.domain.facts import ProfileBinding
from factweave.domain.profiles import ProfileReadsNoCodeError, ProjectWithoutProfileError
from factweave.domain.projects import ProjectName

DEMO = ProjectName("demo")
SOURCES = CodeSources((SourceRule("**/*.py", "python"),), ("**/.*/**",))
CODE_PROFILE = replace(sample_profile("code_python"), code_sources=SOURCES)
CODE_FRAGMENTS = [
    Fragment(
        0,
        "# file: app/a.py, lines 1-2\n# function: f\ndef f():\n    pass",
        ("app/a.py", "f"),
        (),
        (),
        CodeLocation("python", "app/a.py", 1, 2),
    )
]


class World:
    def __init__(self, profile: str | None = "code_python", max_upload_mb: int = 100) -> None:
        self.projects = InMemoryProjectRepository("demo")
        self.store = InMemoryDocumentStore()
        self.files = InMemoryDocumentFiles()
        self.facts = InMemoryFactStore()
        self.profiles = InMemoryProfileRepository(CODE_PROFILE, sample_profile("tender"))
        if profile is not None:
            self.facts.bind_profile(DEMO, ProfileBinding(profile, 1))
        self.code_sources = ReadProjectCodeSources(self.facts, self.profiles)
        self.upload = UploadDocument(
            self.projects,
            self.store,
            self.files,
            FixedClock(),
            max_upload_mb,
            code_sources=self.code_sources,
        )
        self.board = ImportProgressBoard(ManualClock())
        self.converter = FakeConverter()
        self.cutter = FakeCodeCutter(CODE_FRAGMENTS, ArchiveCounts(1, 0, 3))

    def importer(self) -> ImportDocument:
        return ImportDocument(
            self.store, self.files, self.converter, self.board, self.cutter, self.code_sources
        )

    def nothing_written(self) -> bool:
        return self.store.documents == {} and self.files.files == {}


def test_a_code_archive_is_cut_by_code_ingest_not_docling() -> None:
    world = World()
    document = world.upload.execute(DEMO, "app.zip", b"PK", Importer.CODE)
    assert document.importer is Importer.CODE

    world.importer().execute(DEMO, document)

    stored = world.store.get(DEMO, document.id)
    assert stored is not None
    assert stored.status is DocumentStatus.IMPORTED
    assert stored.archive == ArchiveCounts(1, 0, 3)
    assert world.converter.calls == []
    assert world.cutter.calls == [(DocumentFileName("app.zip"), SOURCES)]
    assert world.store.docling_json(DEMO, document.id) is None
    [fragment] = world.store.stored_fragments[(DEMO, document.id)]
    assert fragment.fragment.code == CodeLocation("python", "app/a.py", 1, 2)


def test_a_document_of_the_same_project_still_goes_to_docling() -> None:
    world = World()
    document = world.upload.execute(DEMO, "design.pdf", b"%PDF")
    assert document.importer is Importer.DOCLING

    world.importer().execute(DEMO, document)

    assert [name for name, _ in world.converter.calls] == [DocumentFileName("design.pdf")]
    assert world.cutter.calls == []


def test_a_zip_sent_to_docling_goes_to_docling() -> None:
    world = World()
    document = world.upload.execute(DEMO, "app.zip", b"PK")

    world.importer().execute(DEMO, document)

    assert document.importer is Importer.DOCLING
    assert world.cutter.calls == []


@pytest.mark.parametrize("name", ["app.zip", "APP.ZIP"])
def test_a_zip_is_accepted_in_any_case(name: str) -> None:
    assert World().upload.execute(DEMO, name, b"PK", Importer.CODE).importer is Importer.CODE


def test_a_code_upload_of_another_file_is_refused_and_writes_nothing() -> None:
    world = World()
    with pytest.raises(NotACodeArchiveError, match=r"^app\.tar\.gz: a code import takes a \.zip"):
        world.upload.execute(DEMO, "app.tar.gz", b"x", Importer.CODE)
    assert world.nothing_written()


def test_a_code_upload_to_a_profile_without_code_sources_is_refused() -> None:
    world = World("tender")
    with pytest.raises(ProfileReadsNoCodeError, match=r"^Profile tender reads no code$"):
        world.upload.execute(DEMO, "app.zip", b"PK", Importer.CODE)
    assert world.nothing_written()


def test_a_code_upload_to_a_project_without_profile_is_refused() -> None:
    world = World(None)
    with pytest.raises(ProjectWithoutProfileError, match=r"^Project demo has no profile$"):
        world.upload.execute(DEMO, "app.zip", b"PK", Importer.CODE)
    assert world.nothing_written()


def test_the_rules_of_any_upload_come_first() -> None:
    world = World(max_upload_mb=1)
    with pytest.raises(FileTooLargeError):
        world.upload.execute(DEMO, "app.tar", b"x" * (2 * 1024 * 1024), Importer.CODE)


def test_a_refused_archive_fails_with_the_message_of_code_ingest() -> None:
    world = World()
    world.cutter.error = ConversionFailedError("Unsafe path in archive: ../a.py")
    document = world.upload.execute(DEMO, "app.zip", b"PK", Importer.CODE)

    world.importer().execute(DEMO, document)

    stored = world.store.get(DEMO, document.id)
    assert stored is not None
    assert (stored.status, stored.error) == (
        DocumentStatus.FAILED,
        "Unsafe path in archive: ../a.py",
    )
    assert stored.fragment_count == 0


def test_code_ingest_unavailable_fails_with_a_fixed_message() -> None:
    world = World()
    world.cutter.error = ConverterUnavailableError()
    document = world.upload.execute(DEMO, "app.zip", b"PK", Importer.CODE)

    world.importer().execute(DEMO, document)

    stored = world.store.get(DEMO, document.id)
    assert stored is not None
    assert stored.error == CODE_INGEST_UNAVAILABLE_MESSAGE == "Code ingest service unavailable"


def test_the_cutting_stage_is_reported_and_nothing_waits() -> None:
    world = World()
    stages: list[ImportStage | None] = []
    document = world.upload.execute(DEMO, "app.zip", b"PK", Importer.CODE)

    def record(*_: object) -> None:
        progress = world.board.read(DEMO, document.id)
        stages.append(None if progress is None else progress.stage)

    world.cutter.error = None
    original = world.cutter.cut

    def cut(*args: object, **kwargs: object) -> object:
        result = original(*args, **kwargs)  # type: ignore[arg-type]
        record()
        return result

    world.cutter.cut = cut  # type: ignore[method-assign]
    world.importer().execute(DEMO, document)

    assert stages == [ImportStage.CUTTING]
    stored = world.store.get(DEMO, document.id)
    assert stored is not None
    assert stored.durations is not None
    assert stored.durations.waited_seconds == 0


def test_reimport_uses_the_importer_and_the_current_code_sources() -> None:
    world = World()
    document = world.upload.execute(DEMO, "app.zip", b"PK", Importer.CODE)
    world.importer().execute(DEMO, document)
    later = CodeSources((SourceRule("**/*.sql", "sql"),))
    world.profiles = InMemoryProfileRepository(replace(CODE_PROFILE, code_sources=later))
    world.code_sources = ReadProjectCodeSources(world.facts, world.profiles)

    restarted = ReimportDocument(world.store).execute(DEMO, document.id)
    world.importer().execute(DEMO, restarted)

    assert restarted.importer is Importer.CODE
    assert world.cutter.calls[-1] == (DocumentFileName("app.zip"), later)


def test_reimport_fails_when_the_profile_no_longer_reads_code() -> None:
    world = World()
    document = world.upload.execute(DEMO, "app.zip", b"PK", Importer.CODE)
    world.importer().execute(DEMO, document)
    world.profiles = InMemoryProfileRepository(replace(CODE_PROFILE, code_sources=None))
    world.code_sources = ReadProjectCodeSources(world.facts, world.profiles)

    restarted = ReimportDocument(world.store).execute(DEMO, document.id)
    world.importer().execute(DEMO, restarted)

    stored = world.store.get(DEMO, document.id)
    assert stored is not None
    assert (stored.status, stored.error) == (
        DocumentStatus.FAILED,
        "Profile code_python reads no code",
    )


def test_a_code_archive_is_deleted_like_any_document() -> None:
    world = World()
    document = world.upload.execute(DEMO, "app.zip", b"PK", Importer.CODE)
    world.importer().execute(DEMO, document)

    assert DeleteDocument(world.store, world.files).execute(DEMO, document.id) == DocumentFileName(
        "app.zip"
    )
    assert world.nothing_written() or world.store.list(DEMO) == []


def test_project_code_sources_are_found_only_for_a_profile_reading_code() -> None:
    assert World().code_sources.find(DEMO) == SOURCES
    assert World("tender").code_sources.find(DEMO) is None
    assert World(None).code_sources.find(DEMO) is None
