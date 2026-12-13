import pytest
from fakes import (
    FIXED_NOW,
    SAMPLE_DOCLING_JSON,
    FakeConverter,
    FixedClock,
    InMemoryDocumentFiles,
    InMemoryDocumentStore,
    InMemoryProjectRepository,
    ManualClock,
    sample_fragments,
)

from factweave.application.documents import (
    IMPORT_INTERRUPTED_MESSAGE,
    INGEST_UNAVAILABLE_MESSAGE,
    ORIGINAL_FILE_MISSING_MESSAGE,
    DeleteDocument,
    ImportDocument,
    ListDocuments,
    MarkInterruptedImports,
    OpenProject,
    ReimportDocument,
    UploadDocument,
)
from factweave.application.progress import ImportProgressBoard
from factweave.domain.documents import (
    ConversionFailedError,
    ConverterUnavailableError,
    Document,
    DocumentAlreadyExistsError,
    DocumentFileName,
    DocumentFileNotRemovedError,
    DocumentImportingError,
    DocumentIsImportingError,
    DocumentNotFoundError,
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
        self.clock = ManualClock()
        self.board = ImportProgressBoard(self.clock)

    def importer(self, converter: FakeConverter) -> ImportDocument:
        return ImportDocument(self.store, self.files, converter, self.board)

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
    assert world.store.stored_json[(DEMO, document.id)] == SAMPLE_DOCLING_JSON


def test_import_failure_keeps_the_message_and_stores_no_fragment() -> None:
    world = World()
    document = world.upload.execute(DEMO, "broken.pdf", b"nope")
    converter = FakeConverter(error=ConversionFailedError("could not load document"))
    world.importer(converter).execute(DEMO, document)
    [stored] = world.store.list(DEMO)
    assert stored.status is DocumentStatus.FAILED
    assert stored.error == "could not load document"
    assert world.store.stored_fragments == {}
    assert world.store.stored_json == {}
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


def test_import_without_the_original_file_fails() -> None:
    world = World()
    document = world.upload.execute(DEMO, "gone.pdf", b"%PDF")
    del world.files.files[(DEMO, DocumentFileName("gone.pdf"))]
    converter = FakeConverter()
    world.importer(converter).execute(DEMO, document)
    [stored] = world.store.list(DEMO)
    assert (stored.status, stored.error) == (DocumentStatus.FAILED, "Original file missing")
    assert ORIGINAL_FILE_MISSING_MESSAGE == "Original file missing"
    assert converter.calls == []


def imported_document(world: World, fragment_count: int = 3) -> Document:
    document = world.upload.execute(DEMO, "rc.pdf", b"%PDF")
    world.importer(FakeConverter(fragments=sample_fragments(fragment_count))).execute(
        DEMO, document
    )
    return document


def test_reimport_sets_the_document_back_to_importing_without_fragments() -> None:
    world = World()
    document = imported_document(world)
    restarted = ReimportDocument(world.store).execute(DEMO, document.id)
    assert (restarted.id, restarted.file_name) == (document.id, document.file_name)
    assert (restarted.status, restarted.fragment_count) == (DocumentStatus.IMPORTING, 0)
    assert (DEMO, document.id) not in world.store.stored_fragments
    assert (DEMO, document.id) not in world.store.stored_json


def test_reimport_then_import_stores_the_new_fragments() -> None:
    world = World()
    document = imported_document(world, fragment_count=3)
    old_ids = {s.id for s in world.store.stored_fragments[(DEMO, document.id)]}
    restarted = ReimportDocument(world.store).execute(DEMO, document.id)
    world.importer(FakeConverter(fragments=sample_fragments(2))).execute(DEMO, restarted)
    [stored] = world.store.list(DEMO)
    assert (stored.id, stored.status, stored.fragment_count) == (
        document.id,
        DocumentStatus.IMPORTED,
        2,
    )
    new_ids = {s.id for s in world.store.stored_fragments[(DEMO, document.id)]}
    assert not old_ids & new_ids


def test_reimport_of_a_failed_document_clears_its_error() -> None:
    world = World()
    document = world.upload.execute(DEMO, "broken.pdf", b"x")
    world.importer(FakeConverter(error=ConversionFailedError("bad"))).execute(DEMO, document)
    restarted = ReimportDocument(world.store).execute(DEMO, document.id)
    assert (restarted.status, restarted.error) == (DocumentStatus.IMPORTING, None)


def test_a_reimport_docling_cannot_convert_ends_failed_without_fragments() -> None:
    world = World()
    document = imported_document(world)
    restarted = ReimportDocument(world.store).execute(DEMO, document.id)
    world.importer(FakeConverter(error=ConversionFailedError("bad PDF"))).execute(DEMO, restarted)
    [stored] = world.store.list(DEMO)
    assert (stored.status, stored.error, stored.fragment_count) == (
        DocumentStatus.FAILED,
        "bad PDF",
        0,
    )
    assert (DEMO, document.id) not in world.store.stored_json


def test_reimport_refuses_a_document_still_importing() -> None:
    world = World()
    document = world.upload.execute(DEMO, "rc.pdf", b"%PDF")
    with pytest.raises(DocumentImportingError, match=r"Document rc\.pdf is already importing"):
        ReimportDocument(world.store).execute(DEMO, document.id)


def test_reimport_of_an_unknown_document() -> None:
    with pytest.raises(DocumentNotFoundError, match="Document 9 not found"):
        ReimportDocument(World().store).execute(DEMO, 9)


# ---------------------------------------------------------------- delete (change 0009)


def test_delete_removes_the_document_its_fragments_and_its_file() -> None:
    world = World()
    kept = imported_document(world)
    gone = world.upload.execute(DEMO, "gone.pdf", b"%PDF")
    world.importer(FakeConverter()).execute(DEMO, gone)

    deleted = DeleteDocument(world.store, world.files).execute(DEMO, gone.id)

    assert deleted == DocumentFileName("gone.pdf")
    assert [d.id for d in world.store.list(DEMO)] == [kept.id]
    assert (DEMO, gone.id) not in world.store.stored_fragments
    assert (DEMO, gone.id) not in world.store.stored_json
    assert not world.files.exists(DEMO, DocumentFileName("gone.pdf"))


def test_delete_refuses_an_importing_or_unknown_document_and_changes_nothing() -> None:
    world = World()
    document = world.upload.execute(DEMO, "sample.pdf", b"%PDF")
    delete = DeleteDocument(world.store, world.files)
    with pytest.raises(DocumentIsImportingError, match=r"Document sample\.pdf is importing"):
        delete.execute(DEMO, document.id)
    with pytest.raises(DocumentNotFoundError, match="Document 99 not found"):
        delete.execute(DEMO, 99)
    assert [d.id for d in world.store.list(DEMO)] == [document.id]
    assert world.files.exists(DEMO, DocumentFileName("sample.pdf"))


def test_a_file_that_stays_is_reported_after_the_document_is_deleted() -> None:
    world = World()
    document = imported_document(world)
    world.files.stuck.add(document.file_name)
    with pytest.raises(DocumentFileNotRemovedError):
        DeleteDocument(world.store, world.files).execute(DEMO, document.id)
    assert world.store.list(DEMO) == []
    with pytest.raises(DocumentAlreadyExistsError):  # the file name stays taken
        world.upload.execute(DEMO, str(document.file_name), b"%PDF")
