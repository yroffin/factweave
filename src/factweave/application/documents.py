"""Use cases on documents: upload, import, list, delete, recover interrupted imports."""

from factweave.application.locks import ProjectLocks
from factweave.application.progress import (
    BoardProgress,
    CodeBoardProgress,
    ImportProgressBoard,
    ImportStage,
)
from factweave.domain.documents import (
    CODE_ARCHIVE_SUFFIX,
    Clock,
    CodeCutter,
    CodeSources,
    ConversionFailedError,
    ConverterUnavailableError,
    Document,
    DocumentAlreadyExistsError,
    DocumentConverter,
    DocumentFileName,
    DocumentFiles,
    DocumentImportingError,
    DocumentNotFoundError,
    DocumentStatus,
    DocumentStore,
    FileTooLargeError,
    Importer,
    NotACodeArchiveError,
)
from factweave.domain.facts import FactStore
from factweave.domain.profiles import (
    ProfileNotFoundError,
    ProfileReadsNoCodeError,
    ProfileRepository,
    ProjectWithoutProfileError,
)
from factweave.domain.projects import ProjectName, ProjectNotFoundError, ProjectRepository

INGEST_UNAVAILABLE_MESSAGE = "Ingest service unavailable"
CODE_INGEST_UNAVAILABLE_MESSAGE = "Code ingest service unavailable"
IMPORT_INTERRUPTED_MESSAGE = "Import interrupted"
ORIGINAL_FILE_MISSING_MESSAGE = "Original file missing"

_BYTES_PER_MB = 1024 * 1024


def _existing_project(projects: ProjectRepository, raw_name: str) -> ProjectName:
    try:
        name = ProjectName(raw_name)
    except ValueError as error:
        raise ProjectNotFoundError(raw_name) from error
    if not projects.exists(name):
        raise ProjectNotFoundError(raw_name)
    return name


class OpenProject:
    """Resolve a project name from a URL; raise ProjectNotFoundError if there is none."""

    def __init__(self, projects: ProjectRepository) -> None:
        self._projects = projects

    def execute(self, raw_name: str) -> ProjectName:
        return _existing_project(self._projects, raw_name)


class GetDocument:
    """One document of a project; raise DocumentNotFoundError if there is none."""

    def __init__(self, store: DocumentStore) -> None:
        self._store = store

    def execute(self, project: ProjectName, document_id: int) -> Document:
        document = self._store.get(project, document_id)
        if document is None:
            raise DocumentNotFoundError(document_id)
        return document


class ListDocuments:
    def __init__(self, store: DocumentStore) -> None:
        self._store = store

    def execute(self, project: ProjectName) -> list[Document]:
        return self._store.list(project)


class ReadProjectCodeSources:
    """Which files of a code archive the project's profile reads."""

    def __init__(self, facts: FactStore, profiles: ProfileRepository) -> None:
        self._facts = facts
        self._profiles = profiles

    def find(self, project: ProjectName) -> CodeSources | None:
        """None when the project has no profile, or its profile reads no code."""
        try:
            return self.execute(project)
        except (ProjectWithoutProfileError, ProfileReadsNoCodeError):
            return None

    def execute(self, project: ProjectName) -> CodeSources:
        """Raises ProjectWithoutProfileError or ProfileReadsNoCodeError."""
        binding = self._facts.bound_profile(project)
        if binding is None:
            raise ProjectWithoutProfileError(str(project))
        try:
            sources = self._profiles.get(binding.name).code_sources
        except ProfileNotFoundError:
            sources = None
        if sources is None:
            raise ProfileReadsNoCodeError(binding.name)
        return sources


class UploadDocument:
    """Save an uploaded file and record its document as `importing`, with the importer
    the person chose.

    Every check runs before anything is written. Raises InvalidDocumentNameError,
    FileTooLargeError, DocumentAlreadyExistsError or ProjectNotFoundError; for a code
    archive also NotACodeArchiveError, ProjectWithoutProfileError or
    ProfileReadsNoCodeError.
    """

    def __init__(
        self,
        projects: ProjectRepository,
        store: DocumentStore,
        files: DocumentFiles,
        clock: Clock,
        max_upload_mb: int,
        locks: ProjectLocks | None = None,
        code_sources: ReadProjectCodeSources | None = None,
    ) -> None:
        self._projects = projects
        self._store = store
        self._files = files
        self._clock = clock
        self._max_upload_mb = max_upload_mb
        self._locks = locks or ProjectLocks()
        self._code_sources = code_sources

    def execute(
        self,
        project: ProjectName,
        raw_file_name: str,
        content: bytes,
        importer: Importer = Importer.DOCLING,
    ) -> Document:
        with self._locks.hold(project):  # not while the project is being deleted
            if not self._projects.exists(project):
                raise ProjectNotFoundError(str(project))
            file_name = DocumentFileName.from_upload(raw_file_name)
            if len(content) > self._max_upload_mb * _BYTES_PER_MB:
                raise FileTooLargeError(self._max_upload_mb)
            if self._store.exists(project, file_name) or self._files.exists(project, file_name):
                raise DocumentAlreadyExistsError(file_name)
            if importer is Importer.CODE:
                self._check_code_archive(project, file_name)
            self._files.save(project, file_name, content)
            return self._store.add(project, file_name, self._clock.now(), importer)

    def _check_code_archive(self, project: ProjectName, file_name: DocumentFileName) -> None:
        if not file_name.value.lower().endswith(CODE_ARCHIVE_SUFFIX):
            raise NotACodeArchiveError(file_name)
        if self._code_sources is None:
            raise ProfileReadsNoCodeError(str(project))
        self._code_sources.execute(project)


class ImportDocument:
    """Convert an `importing` document, with docling or code-ingest as its importer
    says, and store its fragments, or mark it `failed`.

    Its stage is on the board while it runs; the durations are stored with the fragments.
    """

    def __init__(
        self,
        store: DocumentStore,
        files: DocumentFiles,
        converter: DocumentConverter,
        board: ImportProgressBoard,
        code_cutter: CodeCutter | None = None,
        code_sources: ReadProjectCodeSources | None = None,
    ) -> None:
        self._store = store
        self._files = files
        self._converter = converter
        self._board = board
        self._code_cutter = code_cutter
        self._code_sources = code_sources

    def execute(self, project: ProjectName, document: Document) -> None:
        self._board.enter(project, document.id, ImportStage.SENDING)
        try:
            self._import(project, document)
        finally:
            self._board.forget(project, document.id)

    def _import(self, project: ProjectName, document: Document) -> None:
        if not self._files.exists(project, document.file_name):
            self._store.fail(project, document.id, ORIGINAL_FILE_MISSING_MESSAGE)
            return
        content = self._files.read(project, document.file_name)
        if document.importer is Importer.CODE:
            self._import_code(project, document, content)
            return
        try:
            conversion = self._converter.convert(
                document.file_name, content, BoardProgress(self._board, project, document.id)
            )
        except ConversionFailedError as error:
            self._store.fail(project, document.id, error.message)
        except ConverterUnavailableError:
            self._store.fail(project, document.id, INGEST_UNAVAILABLE_MESSAGE)
        else:
            self._board.enter(project, document.id, ImportStage.STORING)
            self._store.complete(
                project,
                document.id,
                conversion.fragments,
                conversion.docling_json,
                self._board.durations(project, document.id),
            )

    def _import_code(self, project: ProjectName, document: Document, content: bytes) -> None:
        if self._code_cutter is None or self._code_sources is None:
            self._store.fail(project, document.id, CODE_INGEST_UNAVAILABLE_MESSAGE)
            return
        try:
            sources = self._code_sources.execute(project)  # the profile's, at this moment
        except (ProjectWithoutProfileError, ProfileReadsNoCodeError) as error:
            self._store.fail(project, document.id, str(error))
            return
        try:
            cut = self._code_cutter.cut(
                document.file_name,
                content,
                sources,
                CodeBoardProgress(self._board, project, document.id),
            )
        except ConversionFailedError as error:
            self._store.fail(project, document.id, error.message)
        except ConverterUnavailableError:
            self._store.fail(project, document.id, CODE_INGEST_UNAVAILABLE_MESSAGE)
        else:
            self._board.enter(project, document.id, ImportStage.STORING)
            self._store.complete(
                project,
                document.id,
                cut.fragments,
                None,
                self._board.durations(project, document.id),
                cut.counts,
            )


class ReimportDocument:
    """Set an `imported` or `failed` document back to `importing`, without its fragments.

    The caller then runs ImportDocument on the returned document, as after an upload.
    Raises DocumentNotFoundError or DocumentImportingError.
    """

    def __init__(self, store: DocumentStore, locks: ProjectLocks | None = None) -> None:
        self._store = store
        self._locks = locks or ProjectLocks()

    def execute(self, project: ProjectName, document_id: int) -> Document:
        with self._locks.hold(project):
            document = self._store.get(project, document_id)
            if document is None:
                raise DocumentNotFoundError(document_id)
            if document.status is DocumentStatus.IMPORTING:
                raise DocumentImportingError(document.file_name)
            return self._store.restart(project, document_id)


class DeleteDocument:
    """Delete a document, its fragments and converted document, then its file.

    Raises DocumentNotFoundError or DocumentIsImportingError, and nothing changes; or
    DocumentFileNotRemovedError once the document is deleted but its file stays.
    """

    def __init__(
        self, store: DocumentStore, files: DocumentFiles, locks: ProjectLocks | None = None
    ) -> None:
        self._store = store
        self._files = files
        self._locks = locks or ProjectLocks()

    def execute(self, project: ProjectName, document_id: int) -> DocumentFileName:
        with self._locks.hold(project):
            file_name = self._store.delete(project, document_id)
            self._files.remove(project, file_name)
        return file_name


class MarkInterruptedImports:
    """At startup: no import can still be running, so `importing` documents failed."""

    def __init__(self, projects: ProjectRepository, store: DocumentStore) -> None:
        self._projects = projects
        self._store = store

    def execute(self) -> int:
        count = 0
        for project in self._projects.list_names():
            for document in self._store.list(project):
                if document.status is DocumentStatus.IMPORTING:
                    self._store.fail(project, document.id, IMPORT_INTERRUPTED_MESSAGE)
                    count += 1
        return count
