"""In-memory fakes of the ports, shared by application and UI tests."""

import threading
import unicodedata
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from factweave.domain.checks import (
    Alert,
    AlertFilter,
    AlertFinding,
    AlertKey,
    AlertPage,
    SeverityCounts,
)
from factweave.domain.documents import (
    ArchiveCounts,
    ArchiveCut,
    CodeSources,
    Conversion,
    ConversionFailedError,
    ConversionProgress,
    ConverterUnavailableError,
    Document,
    DocumentAlreadyExistsError,
    DocumentFileName,
    DocumentFileNotRemovedError,
    DocumentImportingError,
    DocumentIsImportingError,
    DocumentNotFoundError,
    DocumentStatus,
    Fragment,
    FragmentFilter,
    FragmentLocation,
    FragmentQuery,
    FragmentSource,
    ImportDurations,
    Importer,
    SearchHit,
    SearchPage,
    SearchTerm,
    StoredFragment,
)
from factweave.domain.facts import (
    Entity,
    EntityFacts,
    EntityRef,
    Fact,
    FactFilter,
    FactSource,
    FactStatus,
    ProfileBinding,
    Proposal,
    ProposalResult,
    Relation,
    Review,
    ReviewCounts,
    ReviewProgress,
    Run,
    RunInfo,
    StatusChange,
    StatusCount,
)
from factweave.domain.profiles import (
    AttributeKind,
    AttributeSpec,
    CheckSpec,
    EntityType,
    Profile,
    ProfileNotFoundError,
    RelationType,
    Vocabulary,
)
from factweave.domain.projects import ProjectName, ProjectNotFoundError


class InMemoryProjectRepository:
    def __init__(self, *names: str) -> None:
        self.names = [ProjectName(n) for n in names]
        self.deleted: list[ProjectName] = []
        self.leftovers = 0  # deletions a stop interrupted

    def list_names(self) -> list[ProjectName]:
        return list(self.names)

    def exists(self, name: ProjectName) -> bool:
        return name in self.names

    def create(self, name: ProjectName) -> None:
        self.names.append(name)

    def delete(self, name: ProjectName) -> None:
        if name not in self.names:
            raise ProjectNotFoundError(name.value)
        self.names.remove(name)
        self.deleted.append(name)

    def purge_deleted(self) -> int:
        purged, self.leftovers = self.leftovers, 0
        return purged


FIXED_NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


class FixedClock:
    def now(self) -> datetime:
        return FIXED_NOW


class ManualClock:
    """A clock that moves only when a test advances it."""

    def __init__(self) -> None:
        self.current = FIXED_NOW

    def now(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


class InMemoryDocumentStore:
    def __init__(self) -> None:
        self.documents: dict[ProjectName, list[Document]] = {}
        self.stored_fragments: dict[tuple[ProjectName, int], list[StoredFragment]] = {}
        self.stored_json: dict[tuple[ProjectName, int], str] = {}
        self._next_id = 1
        self._next_fragment_id = 1

    def add(
        self,
        project: ProjectName,
        file_name: DocumentFileName,
        imported_at: datetime,
        importer: Importer = Importer.DOCLING,
    ) -> Document:
        document = Document(
            self._next_id,
            file_name,
            DocumentStatus.IMPORTING,
            None,
            imported_at,
            0,
            0,
            importer=importer,
        )
        self._next_id += 1
        self.documents.setdefault(project, []).append(document)
        return document

    def exists(self, project: ProjectName, file_name: DocumentFileName) -> bool:
        return any(d.file_name == file_name for d in self.documents.get(project, []))

    def list(self, project: ProjectName) -> list[Document]:
        return list(self.documents.get(project, []))

    def get(self, project: ProjectName, document_id: int) -> Document | None:
        return next((d for d in self.documents.get(project, []) if d.id == document_id), None)

    def _matching(
        self, project: ProjectName, document_id: int, fragment_filter: FragmentFilter
    ) -> list[StoredFragment]:
        return [
            stored
            for stored in self.stored_fragments.get((project, document_id), [])
            if (fragment_filter.page is None or fragment_filter.page in stored.fragment.pages)
            and (
                fragment_filter.section is None
                or fragment_filter.section in stored.fragment.headings
            )
        ]

    def count_fragments(
        self, project: ProjectName, document_id: int, fragment_filter: FragmentFilter
    ) -> int:
        return len(self._matching(project, document_id, fragment_filter))

    def fragments(
        self,
        project: ProjectName,
        document_id: int,
        fragment_filter: FragmentFilter,
        offset: int,
        limit: int,
    ) -> list[StoredFragment]:
        return self._matching(project, document_id, fragment_filter)[offset : offset + limit]

    def fragment_locations(self, project: ProjectName, document_id: int) -> list[FragmentLocation]:
        return [
            FragmentLocation(s.fragment.position, s.fragment.headings, s.fragment.pages)
            for s in self.stored_fragments.get((project, document_id), [])
        ]

    def fragment_offset(
        self, project: ProjectName, document_id: int, fragment_id: int
    ) -> int | None:
        stored = self.stored_fragments.get((project, document_id), [])
        return next((index for index, s in enumerate(stored) if s.id == fragment_id), None)

    def search(self, project: ProjectName, query: FragmentQuery) -> SearchPage:
        """Matches like the FTS5 index, without ranking: hits in document order."""
        hits = [
            SearchHit(
                stored.id,
                document.id,
                document.file_name,
                stored.fragment.position,
                stored.fragment.headings,
                stored.fragment.pages,
                stored.fragment.text[:300],
                stored.fragment.code,
            )
            for document in self.documents.get(project, [])
            if query.document_id in (None, document.id)
            for stored in self.stored_fragments.get((project, document.id), [])
            if all(any(_matches(term, stored.fragment) for term in group) for group in query.terms)
        ]
        page = hits[query.offset : query.offset + query.limit]
        next_offset = query.offset + len(page)
        return SearchPage(
            page, len(hits), next_offset if page and next_offset < len(hits) else None
        )

    def fragments_by_id(
        self, project: ProjectName, fragment_ids: Sequence[int]
    ) -> list[StoredFragment]:
        return [
            stored
            for (owner, _), fragments in self.stored_fragments.items()
            if owner == project
            for stored in fragments
            if stored.id in fragment_ids
        ]

    def fragment_sources(
        self, project: ProjectName, fragment_ids: Sequence[int]
    ) -> list[FragmentSource]:
        names = {d.id: str(d.file_name) for d in self.documents.get(project, [])}
        return [
            FragmentSource(
                stored.id,
                document_id,
                names[document_id],
                stored.fragment.pages,
                stored.fragment.code,
            )
            for (owner, document_id), fragments in self.stored_fragments.items()
            if owner == project
            for stored in fragments
            if stored.id in fragment_ids
        ]

    def _update(self, project: ProjectName, document_id: int, **changes: object) -> None:
        documents = self.documents[project]
        index = next(i for i, d in enumerate(documents) if d.id == document_id)
        documents[index] = replace(documents[index], **changes)  # type: ignore[arg-type]

    def complete(
        self,
        project: ProjectName,
        document_id: int,
        fragments: Sequence[Fragment],
        docling_json: str | None,
        durations: ImportDurations | None = None,
        archive: ArchiveCounts | None = None,
    ) -> None:
        if docling_json is not None:
            self.stored_json[(project, document_id)] = docling_json
        stored = []
        for fragment in fragments:
            stored.append(StoredFragment(self._next_fragment_id, fragment))
            self._next_fragment_id += 1
        self.stored_fragments[(project, document_id)] = stored
        self._update(
            project,
            document_id,
            status=DocumentStatus.IMPORTED,
            error=None,
            fragment_count=len(fragments),
            page_count=max((page for f in fragments for page in f.pages), default=0),
            durations=durations,
            archive=archive,
        )

    def docling_json(self, project: ProjectName, document_id: int) -> str | None:
        return self.stored_json.get((project, document_id))

    def docling_json_size(self, project: ProjectName, document_id: int) -> int | None:
        stored = self.stored_json.get((project, document_id))
        return None if stored is None else len(stored.encode())

    def restart(self, project: ProjectName, document_id: int) -> Document:
        current = self.get(project, document_id)
        if current is None:
            raise DocumentNotFoundError(document_id)
        if current.status is DocumentStatus.IMPORTING:
            raise DocumentImportingError(current.file_name)
        self.stored_fragments.pop((project, document_id), None)
        self.stored_json.pop((project, document_id), None)
        self._update(
            project,
            document_id,
            status=DocumentStatus.IMPORTING,
            error=None,
            fragment_count=0,
            page_count=0,
            durations=None,
            archive=None,
        )
        document = self.get(project, document_id)
        assert document is not None
        return document

    def fail(self, project: ProjectName, document_id: int, error: str) -> None:
        self._update(project, document_id, status=DocumentStatus.FAILED, error=error)

    def delete(self, project: ProjectName, document_id: int) -> DocumentFileName:
        current = self.get(project, document_id)
        if current is None:
            raise DocumentNotFoundError(document_id)
        if current.status is DocumentStatus.IMPORTING:
            raise DocumentIsImportingError(current.file_name)
        self.stored_fragments.pop((project, document_id), None)
        self.stored_json.pop((project, document_id), None)
        self.documents[project].remove(current)
        return current.file_name


def _tokens(text: str) -> list[str]:
    """Words without case and diacritics, as the FTS5 tokenizer sees them."""
    plain = "".join(
        c for c in unicodedata.normalize("NFD", text.casefold()) if not unicodedata.combining(c)
    )
    return "".join(c if c.isalnum() else " " for c in plain).split()


def _matches(term: SearchTerm, fragment: Fragment) -> bool:
    words = [token for word in term.words for token in _tokens(word)]
    for column in (fragment.text, " ".join(fragment.headings)):
        tokens = _tokens(column)
        for start in range(len(tokens) - len(words) + 1):
            window = tokens[start : start + len(words)]
            if window[:-1] == words[:-1] and (
                window[-1].startswith(words[-1]) if term.prefix else window[-1] == words[-1]
            ):
                return True
    return False


class InMemoryDocumentFiles:
    def __init__(self) -> None:
        self.files: dict[tuple[ProjectName, DocumentFileName], bytes] = {}
        self.stuck: set[DocumentFileName] = set()  # files that cannot be removed

    def exists(self, project: ProjectName, file_name: DocumentFileName) -> bool:
        return (project, file_name) in self.files

    def save(self, project: ProjectName, file_name: DocumentFileName, content: bytes) -> None:
        if (project, file_name) in self.files:
            raise DocumentAlreadyExistsError(file_name)
        self.files[(project, file_name)] = content

    def read(self, project: ProjectName, file_name: DocumentFileName) -> bytes:
        return self.files[(project, file_name)]

    def remove(self, project: ProjectName, file_name: DocumentFileName) -> None:
        if file_name in self.stuck:
            raise DocumentFileNotRemovedError(file_name)
        self.files.pop((project, file_name), None)


SAMPLE_DOCLING_JSON = '{"schema_name": "DoclingDocument", "texts": []}'


def sample_fragments(count: int = 2) -> list[Fragment]:
    return [
        Fragment(i, f"Heading\nText {i}", ("Heading",), (i + 1,), (f"#/texts/{i}",))
        for i in range(count)
    ]


class FakeConverter:
    """Returns fragments, or raises; `gate` lets a test hold a conversion running.

    `steps` run with the progress before the gate, as a real converter reports it.
    """

    def __init__(
        self,
        fragments: list[Fragment] | None = None,
        error: Exception | None = None,
        docling_json: str = SAMPLE_DOCLING_JSON,
    ) -> None:
        self.fragments = sample_fragments() if fragments is None else fragments
        self.error = error
        self.docling_json = docling_json
        self.gate = threading.Event()
        self.gate.set()
        self.calls: list[tuple[DocumentFileName, bytes]] = []
        self.steps: list[Callable[[ConversionProgress], None]] = []

    def convert(
        self,
        file_name: DocumentFileName,
        content: bytes,
        progress: ConversionProgress | None = None,
    ) -> Conversion:
        self.calls.append((file_name, content))
        for step in self.steps:
            assert progress is not None
            step(progress)
        self.gate.wait(timeout=10)
        if self.error is not None:
            raise self.error
        return Conversion(self.fragments, self.docling_json)


class FakeCodeCutter:
    """Returns the fragments of an archive, or raises; records the sources it got."""

    def __init__(
        self,
        fragments: list[Fragment] | None = None,
        counts: ArchiveCounts | None = None,
        error: Exception | None = None,
    ) -> None:
        self.fragments = fragments or []
        self.counts = counts or ArchiveCounts(len(self.fragments), 0, 0)
        self.error = error
        self.calls: list[tuple[DocumentFileName, CodeSources]] = []

    def cut(
        self,
        file_name: DocumentFileName,
        content: bytes,
        sources: CodeSources,
        progress: ConversionProgress | None = None,
    ) -> ArchiveCut:
        self.calls.append((file_name, sources))
        if progress is not None:
            progress.converting()
        if self.error is not None:
            raise self.error
        return ArchiveCut(self.fragments, self.counts)


__all__ = [
    "SAMPLE_DOCLING_JSON",
    "ConversionFailedError",
    "ConverterUnavailableError",
    "FakeCodeCutter",
    "FakeConverter",
    "FixedClock",
    "InMemoryDocumentFiles",
    "InMemoryDocumentStore",
    "InMemoryProjectRepository",
    "ManualClock",
    "sample_fragments",
]


def sample_profile(name: str = "tender", description: str = "Public tenders.") -> Profile:
    """A small profile shaped like profiles/tender.yaml."""
    k = AttributeKind
    return Profile(
        name=name,
        version=1,
        description=description,
        vocabularies=(
            Vocabulary("procedure", ("MAPA", "OPEN_TENDER", "OTHER")),
            Vocabulary("tax_basis", ("HT", "TTC")),
            Vocabulary("duration_unit", ("days", "months")),
            Vocabulary("milestone_kind", ("submission_deadline", "questions_deadline")),
        ),
        entity_types=(
            EntityType(
                "consultation",
                "The tender itself.",
                (
                    AttributeSpec("buyer", k.STRING, required=True),
                    AttributeSpec("title", k.TEXT, required=True),
                    AttributeSpec("cpv_codes", k.LIST_OF_STRINGS, many=True),
                    AttributeSpec("procedure", k.ENUM, vocab="procedure"),
                    AttributeSpec("estimated_amount", k.MONEY),
                    AttributeSpec("is_split_into_lots", k.BOOL),
                    AttributeSpec("offer_validity", k.DURATION),
                ),
            ),
            EntityType("lot", None, (AttributeSpec("number", k.STRING, required=True),)),
            EntityType(
                "milestone",
                None,
                (
                    AttributeSpec("kind", k.ENUM, required=True, vocab="milestone_kind"),
                    AttributeSpec("at", k.DATETIME),
                    AttributeSpec("date", k.DATE),
                ),
            ),
            EntityType(
                "criterion",
                None,
                (AttributeSpec("weight", k.PERCENT), AttributeSpec("points", k.INT)),
            ),
            EntityType("required_document", None, (AttributeSpec("name", k.STRING),)),
            EntityType(
                "submission",
                None,
                (AttributeSpec("platform_url", k.URL), AttributeSpec("email", k.EMAIL)),
            ),
        ),
        relation_types=(
            RelationType("HAS_LOT", ("consultation",), "lot"),
            RelationType("HAS_MILESTONE", ("consultation", "lot"), "milestone"),
            RelationType("EVALUATES", ("criterion",), "required_document"),
        ),
        checks=(CheckSpec("deadline_order", "error", "Questions before submission."),),
    )


class InMemoryProfileRepository:
    def __init__(self, *profiles: Profile) -> None:
        self._profiles = {profile.name: profile for profile in profiles}

    def get(self, name: str) -> Profile:
        if name not in self._profiles:
            raise ProfileNotFoundError(name)
        return self._profiles[name]

    def names(self) -> list[str]:
        return sorted(self._profiles)


class InMemoryFactStore:
    """Facts of each project in memory; `fragments` are the fragment ids that exist,
    `documents` the file name of the document of some of them (`doc.pdf` otherwise)."""

    def __init__(
        self, fragments: set[int] | None = None, documents: dict[int, str] | None = None
    ) -> None:
        self.fragments = fragments or set()
        self.documents = documents or {}
        self.document_ids: dict[int, int] = {}
        """Document id of some fragments (1 otherwise)."""
        self.bindings: dict[ProjectName, ProfileBinding] = {}
        self.runs_written: list[tuple[ProjectName, RunInfo]] = []
        self.stored: dict[ProjectName, list[EntityFacts]] = {}
        self._next_id = 1

    def _id(self) -> int:
        self._next_id += 1
        return self._next_id - 1

    def bound_profile(self, project: ProjectName) -> ProfileBinding | None:
        return self.bindings.get(project)

    def bind_profile(self, project: ProjectName, binding: ProfileBinding) -> None:
        self.bindings[project] = binding

    def entity_count(self, project: ProjectName) -> int:
        return len(self.stored.get(project, []))

    def entity_types(self, project: ProjectName, entity_ids: AbstractSet[int]) -> dict[int, str]:
        return {
            item.entity.id: item.entity.type
            for item in self.stored.get(project, [])
            if item.entity.id in entity_ids
        }

    def existing_fragments(self, project: ProjectName, fragment_ids: AbstractSet[int]) -> set[int]:
        return set(fragment_ids) & self.fragments

    def fact_sources(self, project: ProjectName, entity_ids: AbstractSet[int]) -> set[FactSource]:
        return {
            FactSource(f.entity_id, f.attribute, f.fragment_id)
            for item in self.stored.get(project, [])
            for f in item.facts
            if f.entity_id in entity_ids and f.status is not FactStatus.REJECTED
        }

    def set_fact_status(self, project: ProjectName, fact_id: int, status: FactStatus) -> None:
        """What the UI does when a human validates or rejects a fact."""
        stored = self.stored[project]
        for index, item in enumerate(stored):
            facts = tuple(replace(f, status=status) if f.id == fact_id else f for f in item.facts)
            stored[index] = replace(item, facts=facts)

    def write(
        self, project: ProjectName, binding: ProfileBinding, run: RunInfo, proposal: Proposal
    ) -> ProposalResult:
        self.bindings[project] = binding
        self.runs_written.append((project, run))
        run_id = len(self.runs_written)
        stored = self.stored.setdefault(project, [])
        ids = {e.key: self._id() for e in proposal.entities}
        for e in proposal.entities:
            entity = Entity(ids[e.key], e.type, e.label, run_id, FactStatus.PROPOSED)
            stored.append(EntityFacts(entity, (), ()))

        def resolve(ref: EntityRef) -> int:
            return ids[ref.key] if ref.key is not None else int(ref.entity_id or 0)

        labels = {item.entity.id: item.entity.label for item in stored}
        for index, item in enumerate(stored):
            facts = tuple(
                Fact(
                    self._id(),
                    item.entity.id,
                    f.attribute,
                    f.value,
                    f.unit,
                    f.raw_text,
                    f.fragment_id,
                    self.document_ids.get(f.fragment_id, 1),
                    self.documents.get(f.fragment_id, "doc.pdf"),
                    run_id,
                    FactStatus.PROPOSED,
                    run.created_at,
                )
                for f in proposal.facts
                if resolve(f.entity) == item.entity.id
            )
            entity = item.entity
            if facts and entity.status is FactStatus.VALIDATED:
                entity = replace(entity, status=FactStatus.PROPOSED)
            relations = tuple(
                Relation(
                    self._id(),
                    r.type,
                    item.entity.id,
                    resolve(r.target),
                    labels.get(resolve(r.target), ""),
                    r.fragment_id,
                    run_id,
                    FactStatus.PROPOSED,
                )
                for r in proposal.relations
                if resolve(r.source) == item.entity.id
            )
            stored[index] = replace(
                item,
                entity=entity,
                facts=item.facts + facts,
                relations=item.relations + relations,
            )
        return ProposalResult(run_id, ids)

    def _matching(self, project: ProjectName, fact_filter: FactFilter) -> list[EntityFacts]:
        found = []
        for item in self.stored.get(project, []):
            if fact_filter.entity_type not in (None, item.entity.type):
                continue
            if fact_filter.entity_ids is not None and item.entity.id not in fact_filter.entity_ids:
                continue
            text = (fact_filter.text or "").strip().casefold()
            if text and not (
                text in item.entity.label.casefold()
                or any(text in str(f.value).casefold() for f in item.facts)
            ):
                continue
            facts = tuple(
                f
                for f in item.facts
                if fact_filter.attribute in (None, f.attribute)
                and fact_filter.status in (None, f.status)
                and fact_filter.run_id in (None, f.run_id)
                and fact_filter.document_id in (None, f.document_id)
            )
            if fact_filter.narrows_facts and not facts:
                continue
            relations = tuple(
                r
                for r in item.relations
                if fact_filter.status in (None, r.status)
                and fact_filter.run_id in (None, r.run_id)
                and fact_filter.document_id in (None, self.document_ids.get(r.fragment_id, 1))
            )
            found.append(EntityFacts(item.entity, facts, relations))
        return found

    def count_entities(self, project: ProjectName, fact_filter: FactFilter) -> int:
        return len(self._matching(project, fact_filter))

    def entities(
        self, project: ProjectName, fact_filter: FactFilter, offset: int, limit: int
    ) -> list[EntityFacts]:
        return self._matching(project, fact_filter)[offset : offset + limit]

    def fact(self, project: ProjectName, fact_id: int) -> Fact | None:
        facts = (f for item in self.stored.get(project, []) for f in item.facts)
        return next((f for f in facts if f.id == fact_id), None)

    def relation(self, project: ProjectName, relation_id: int) -> Relation | None:
        relations = (r for item in self.stored.get(project, []) for r in item.relations)
        return next((r for r in relations if r.id == relation_id), None)

    def entity(self, project: ProjectName, entity_id: int) -> EntityFacts | None:
        items = self.stored.get(project, [])
        return next((item for item in items if item.entity.id == entity_id), None)

    def relations_of(self, project: ProjectName, entity_id: int) -> list[Relation]:
        relations = [r for item in self.stored.get(project, []) for r in item.relations]
        return sorted(
            (r for r in relations if entity_id in (r.source_id, r.target_id)), key=lambda r: r.id
        )

    def apply_review(self, project: ProjectName, review: Review) -> None:
        def changed(changes: tuple[StatusChange, ...]) -> dict[int, FactStatus]:
            return {change.id: change.status for change in changes}

        facts, relations, entities = (
            changed(review.facts),
            changed(review.relations),
            changed(review.entities),
        )
        stamp = {"reviewed_at": review.reviewed_at, "review_note": review.note}
        stored = self.stored[project]
        for index, item in enumerate(stored):
            stored[index] = EntityFacts(
                replace(item.entity, status=entities.get(item.entity.id, item.entity.status)),
                tuple(
                    replace(f, status=facts[f.id], **stamp) if f.id in facts else f  # type: ignore[arg-type]
                    for f in item.facts
                ),
                tuple(
                    replace(r, status=relations[r.id], **stamp) if r.id in relations else r  # type: ignore[arg-type]
                    for r in item.relations
                ),
            )

    def status_counts(self, project: ProjectName) -> list[StatusCount]:
        counts: dict[tuple[str, FactStatus], int] = {}
        for item in self.stored.get(project, []):
            key = (item.entity.type, item.entity.status)
            counts[key] = counts.get(key, 0) + 1
        return [StatusCount(t, s, n) for (t, s), n in sorted(counts.items())]

    def runs(self, project: ProjectName) -> list[Run]:
        return [
            Run(index + 1, run) for index, (p, run) in enumerate(self.runs_written) if p == project
        ]

    def review_progress(self, project: ProjectName) -> ReviewProgress:
        stored = self.stored.get(project, [])
        facts = [f.status for item in stored for f in item.facts]
        relations = [r.status for item in stored for r in item.relations]

        def counts(statuses: list[FactStatus]) -> ReviewCounts:
            return ReviewCounts(*(statuses.count(s) for s in FactStatus))

        return ReviewProgress(counts(facts), counts(relations))


class FakeCheckRunner:
    """Implements the check ids given, for the profiles of `profiles` (every profile
    when None); each returns the findings set for it."""

    def __init__(self, *implemented: str, profiles: frozenset[str] | None = None) -> None:
        self.findings: dict[str, list[AlertFinding]] = {i: [] for i in implemented}
        self.profiles = profiles
        self.ran: list[list[str]] = []

    def implemented(self, profile: str) -> frozenset[str]:
        if self.profiles is not None and profile not in self.profiles:
            return frozenset()
        return frozenset(self.findings)

    def run(
        self, project: ProjectName, profile: Profile, checks: Sequence[CheckSpec]
    ) -> list[AlertFinding]:
        self.ran.append([check.id for check in checks])
        return [finding for check in checks for finding in self.findings[check.id]]


class InMemoryAlertStore:
    """Alerts in memory, without facts (AlertFact needs the fact table)."""

    def __init__(self) -> None:
        self.stored: dict[ProjectName, list[Alert]] = {}
        self.keys: dict[int, AlertKey] = {}
        """Key of each alert (its facts are not stored here)."""
        self._next_id = 1

    def replace(
        self,
        project: ProjectName,
        check_ids: AbstractSet[str],
        findings: Sequence[AlertFinding],
        now: datetime,
    ) -> None:
        found = {finding.key: finding for finding in findings}
        kept = []
        for alert in self.stored.get(project, []):
            if alert.check_id not in check_ids:
                kept.append(alert)
            elif (match := found.pop(self.keys[alert.id], None)) is not None:
                kept.append(replace(alert, message=match.message, severity=match.severity))
        for key, finding in found.items():
            entity_ids = tuple(sorted(finding.entity_ids))
            kept.append(
                Alert(self._next_id, key.check_id, finding.severity, finding.message, (),
                      entity_ids, now)
            )  # fmt: skip
            self.keys[self._next_id] = key
            self._next_id += 1
        self.stored[project] = kept

    def _matching(self, project: ProjectName, alert_filter: AlertFilter) -> list[Alert]:
        return sorted(
            (
                a
                for a in self.stored.get(project, [])
                if alert_filter.severity in (None, a.severity)
                and alert_filter.check_id in (None, a.check_id)
                and (alert_filter.include_dismissed or not a.dismissed)
            ),
            key=lambda a: (a.severity.rank, a.id),
        )

    def alerts(
        self, project: ProjectName, alert_filter: AlertFilter, offset: int, limit: int
    ) -> AlertPage:
        matching = self._matching(project, alert_filter)
        page = matching[offset : offset + limit]
        end = offset + len(page)
        return AlertPage(page, len(matching), end if end < len(matching) else None)

    def alert(self, project: ProjectName, alert_id: int) -> Alert | None:
        return next((a for a in self.stored.get(project, []) if a.id == alert_id), None)

    def counts(self, project: ProjectName) -> SeverityCounts:
        alerts = self.stored.get(project, [])
        open_alerts = [a for a in alerts if not a.dismissed]
        return SeverityCounts(
            error=sum(1 for a in open_alerts if a.severity.value == "error"),
            warning=sum(1 for a in open_alerts if a.severity.value == "warning"),
            info=sum(1 for a in open_alerts if a.severity.value == "info"),
            dismissed=len(alerts) - len(open_alerts),
        )

    def set_dismissed(
        self, project: ProjectName, alert_id: int, at: datetime | None, note: str | None
    ) -> None:
        self.stored[project] = [
            replace(a, dismissed_at=at, dismiss_note=note) if a.id == alert_id else a
            for a in self.stored.get(project, [])
        ]

    def open_alerts_by_entity(self, project: ProjectName) -> dict[int, int]:
        counts: dict[int, int] = {}
        for alert in self.stored.get(project, []):
            if not alert.dismissed:
                for entity_id in alert.entity_ids:
                    counts[entity_id] = counts.get(entity_id, 0) + 1
        return counts
