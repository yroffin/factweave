"""Stages and durations of running imports (change 0010)."""

from fakes import (
    FakeConverter,
    InMemoryDocumentFiles,
    InMemoryDocumentStore,
    ManualClock,
)

from factweave.application.documents import ImportDocument, ReimportDocument
from factweave.application.progress import ImportProgress, ImportProgressBoard, ImportStage
from factweave.domain.documents import (
    ConversionFailedError,
    ConversionProgress,
    Document,
    DocumentFileName,
    ImportDurations,
)
from factweave.domain.projects import ProjectName

DEMO = ProjectName("demo")


class World:
    def __init__(self) -> None:
        self.clock = ManualClock()
        self.board = ImportProgressBoard(self.clock)
        self.store = InMemoryDocumentStore()
        self.files = InMemoryDocumentFiles()
        self.converter = FakeConverter()
        self.importer = ImportDocument(self.store, self.files, self.converter, self.board)
        self.seen: list[ImportProgress | None] = []

    def document(self) -> Document:
        name = DocumentFileName("rc.pdf")
        self.files.save(DEMO, name, b"%PDF")
        return self.store.add(DEMO, name, self.clock.now())

    def look(self, document: Document) -> None:
        self.seen.append(self.board.read(DEMO, document.id))


def test_the_import_goes_through_its_stages_and_keeps_its_durations() -> None:
    world = World()
    document = world.document()

    def run(progress: ConversionProgress) -> None:
        world.look(document)
        world.clock.advance(5)
        progress.waiting(2)
        world.clock.advance(3)
        world.look(document)
        progress.waiting(1)  # moving up the queue keeps the start of the wait
        world.clock.advance(4)
        world.look(document)
        progress.converting()
        world.clock.advance(30)
        world.look(document)

    world.converter.steps.append(run)
    world.importer.execute(DEMO, document)

    assert world.seen == [
        ImportProgress(ImportStage.SENDING, None, 0),
        ImportProgress(ImportStage.WAITING, 2, 3),
        ImportProgress(ImportStage.WAITING, 1, 7),
        ImportProgress(ImportStage.CONVERTING, None, 30),
    ]
    imported = world.store.get(DEMO, document.id)
    assert imported is not None
    assert imported.durations == ImportDurations(waited_seconds=7, converted_seconds=30)
    assert world.board.read(DEMO, document.id) is None  # forgotten once done


def test_the_stage_is_storing_while_the_result_is_stored() -> None:
    world = World()
    document = world.document()
    complete = world.store.complete

    def storing(*args: object, **kwargs: object) -> None:
        world.look(document)
        complete(*args, **kwargs)  # type: ignore[arg-type]

    world.store.complete = storing  # type: ignore[method-assign]
    world.importer.execute(DEMO, document)
    assert world.seen == [ImportProgress(ImportStage.STORING, None, 0)]


def test_a_converter_reporting_nothing_gives_zero_durations() -> None:
    world = World()
    document = world.document()
    world.converter.steps.append(lambda _: world.clock.advance(9))
    world.importer.execute(DEMO, document)
    imported = world.store.get(DEMO, document.id)
    assert imported is not None
    assert imported.durations == ImportDurations(waited_seconds=0, converted_seconds=9)


def test_a_failed_import_is_forgotten_and_has_no_durations() -> None:
    world = World()
    world.converter.error = ConversionFailedError("broken")
    document = world.document()
    world.importer.execute(DEMO, document)
    failed = world.store.get(DEMO, document.id)
    assert failed is not None
    assert failed.durations is None
    assert world.board.read(DEMO, document.id) is None


def test_a_reimport_replaces_the_durations_and_a_failed_one_leaves_none() -> None:
    world = World()
    document = world.document()
    world.converter.steps.append(lambda p: (p.converting(), world.clock.advance(10)))
    world.importer.execute(DEMO, document)

    restarted = ReimportDocument(world.store).execute(DEMO, document.id)
    assert restarted.durations is None
    world.converter.steps = [lambda p: (p.converting(), world.clock.advance(4))]
    world.importer.execute(DEMO, restarted)
    again = world.store.get(DEMO, document.id)
    assert again is not None
    assert again.durations == ImportDurations(0, 4)

    restarted = ReimportDocument(world.store).execute(DEMO, document.id)
    world.converter.error = ConversionFailedError("broken")
    world.importer.execute(DEMO, restarted)
    failed = world.store.get(DEMO, document.id)
    assert failed is not None
    assert failed.durations is None


def test_unknown_imports_have_no_progress() -> None:
    assert ImportProgressBoard(ManualClock()).read(DEMO, 1) is None
