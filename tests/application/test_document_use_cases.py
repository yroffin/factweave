import pytest
from fakes import (
    FIXED_NOW,
    FakeConverter,
    FixedClock,
    InMemoryDocumentFiles,
    InMemoryDocumentStore,
    InMemoryProjectRepository,
    sample_fragments,
)

from factweave.application.documents import (
    IMPORT_INTERRUPTED_MESSAGE,
    INGEST_UNAVAILABLE_MESSAGE,
    ImportDocument,
    ListDocuments,
    MarkInterruptedImports,
    OpenProject,
    UploadDocument,
)
from factweave.domain.documents import (
    ConversionFailedError,
    ConverterUnavailableError,
    DocumentAlreadyExistsError,
    DocumentFileName,
    DocumentStatus,
    FileTooLargeError,
    InvalidDocumentNameError,
)
from factweave.domain.projects import ProjectName, ProjectNotFoundError

DEMO = ProjectName("demo")
MB = 1024 * 1024


class World:
    def __init__(self, max_upload_mb: int = 100) -> None:
        self.projects = InMemoryProjectRepository("demo")
        self.store = InMemoryDocumentStore()
        self.files = InMemoryDocumentFiles()
        self.upload = UploadDocument(
            self.projects, self.store, self.files, FixedClock(), max_upload_mb
        )

    def importer(self, converter: FakeConverter) -> ImportDocument:
        return ImportDocument(self.store, self.files, converter)

    def nothing_written(self) -> bool:
        return self.store.documents == {} and self.files.files == {}


def test_upload_saves_the_file_and_records_an_importing_document() -> None:
    world = World()
    document = world.upload.execute(DEMO, "sample.pdf", b"%PDF")
    assert document.status is DocumentStatus.IMPORTING
    assert document.file_name == DocumentFileName("sample.pdf")
    assert document.imported_at == FIXED_NOW
    assert world.files.read(DEMO, DocumentFileName("sample.pdf")) == b"%PDF"
    assert ListDocuments(world.store).execute(DEMO) == [document]


def test_upload_keeps_the_base_name_only() -> None:
    world = World()
    document = world.upload.execute(DEMO, "../../evil.pdf", b"x")
    assert document.file_name == DocumentFileName("evil.pdf")


def test_upload_refuses_an_existing_document_and_writes_nothing_more() -> None:
    world = World()
    world.upload.execute(DEMO, "sample.pdf", b"first")
    with pytest.raises(DocumentAlreadyExistsError, match=r"Document sample\.pdf already exists"):
        world.upload.execute(DEMO, "sample.pdf", b"second")
    assert world.files.read(DEMO, DocumentFileName("sample.pdf")) == b"first"
    assert len(world.store.list(DEMO)) == 1


def test_upload_refuses_a_file_already_in_files_without_document() -> None:
    world = World()
    world.files.save(DEMO, DocumentFileName("orphan.pdf"), b"x")
    with pytest.raises(DocumentAlreadyExistsError):
        world.upload.execute(DEMO, "orphan.pdf", b"y")
    assert world.store.list(DEMO) == []


def test_upload_refuses_a_file_larger_than_the_limit() -> None:
    world = World(max_upload_mb=1)
    world.upload.execute(DEMO, "exact.pdf", b"x" * MB)  # the limit itself is accepted
    with pytest.raises(FileTooLargeError, match="File larger than 1 MB"):
        world.upload.execute(DEMO, "big.pdf", b"x" * (MB + 1))
    assert not world.files.exists(DEMO, DocumentFileName("big.pdf"))


def test_upload_refuses_an_invalid_name() -> None:
    world = World()
    with pytest.raises(InvalidDocumentNameError):
        world.upload.execute(DEMO, "..", b"x")
    assert world.nothing_written()


def test_upload_refuses_an_unknown_project() -> None:
    world = World()
    with pytest.raises(ProjectNotFoundError):
        world.upload.execute(ProjectName("other"), "a.pdf", b"x")
    assert world.nothing_written()


def test_import_stores_the_fragments_and_marks_imported() -> None:
    world = World()
    document = world.upload.execute(DEMO, "sample.pdf", b"%PDF")
    converter = FakeConverter(fragments=sample_fragments(3))
    world.importer(converter).execute(DEMO, document)
    assert converter.calls == [(DocumentFileName("sample.pdf"), b"%PDF")]
    [stored] = world.store.list(DEMO)
    assert stored.status is DocumentStatus.IMPORTED
    assert stored.fragment_count == 3
    assert [
        s.fragment for s in world.store.stored_fragments[(DEMO, document.id)]
    ] == sample_fragments(3)


def test_import_failure_keeps_the_message_and_stores_no_fragment() -> None:
    world = World()
    document = world.upload.execute(DEMO, "broken.pdf", b"nope")
    converter = FakeConverter(error=ConversionFailedError("could not load document"))
    world.importer(converter).execute(DEMO, document)
    [stored] = world.store.list(DEMO)
    assert stored.status is DocumentStatus.FAILED
    assert stored.error == "could not load document"
    assert world.store.stored_fragments == {}
    assert world.files.exists(DEMO, DocumentFileName("broken.pdf"))


def test_import_with_ingest_unreachable_fails_with_a_fixed_message() -> None:
    world = World()
    document = world.upload.execute(DEMO, "sample.pdf", b"%PDF")
    world.importer(FakeConverter(error=ConverterUnavailableError())).execute(DEMO, document)
    [stored] = world.store.list(DEMO)
    assert stored.status is DocumentStatus.FAILED
    assert stored.error == INGEST_UNAVAILABLE_MESSAGE == "Ingest service unavailable"


def test_mark_interrupted_imports_fails_only_importing_documents() -> None:
    world = World()
    world.projects.names.append(ProjectName("other"))
    running = world.upload.execute(DEMO, "running.pdf", b"x")
    done = world.upload.execute(DEMO, "done.pdf", b"x")
    world.importer(FakeConverter()).execute(DEMO, done)
    elsewhere = world.upload.execute(ProjectName("other"), "b.pdf", b"x")

    assert MarkInterruptedImports(world.projects, world.store).execute() == 2

    by_name = {str(d.file_name): d for d in world.store.list(DEMO)}
    assert by_name["running.pdf"].status is DocumentStatus.FAILED
    assert by_name["running.pdf"].error == IMPORT_INTERRUPTED_MESSAGE == "Import interrupted"
    assert by_name["done.pdf"].status is DocumentStatus.IMPORTED
    [other] = world.store.list(ProjectName("other"))
    assert other.id == elsewhere.id and other.status is DocumentStatus.FAILED
    assert running.id != done.id


def test_open_project() -> None:
    open_project = OpenProject(InMemoryProjectRepository("demo"))
    assert open_project.execute("demo") == DEMO
    for name in ["missing", "Not Valid", ""]:
        with pytest.raises(ProjectNotFoundError):
            open_project.execute(name)
