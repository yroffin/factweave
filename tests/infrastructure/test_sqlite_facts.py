"""SqliteFactStore, and the documents whose fragments are cited, on a real database."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes import sample_fragments

from factweave.domain.documents import DocumentCitedError, DocumentFileName, FragmentFilter
from factweave.domain.facts import (
    EntityRef,
    FactFilter,
    FactSource,
    FactStatus,
    ProfileBinding,
    Proposal,
    ProposedEntity,
    ProposedFactLine,
    ProposedRelation,
    Review,
    ReviewCounts,
    ReviewProgress,
    RunInfo,
    StatusChange,
    StatusCount,
)
from factweave.domain.projects import ProjectName
from factweave.infrastructure.sqlite_documents import MIGRATIONS, SqliteDocumentStore
from factweave.infrastructure.sqlite_facts import SqliteFactStore

DEMO = ProjectName("demo")
NOW = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
TENDER = ProfileBinding("tender", 2)


@pytest.fixture
def documents(tmp_path: Path) -> SqliteDocumentStore:
    (tmp_path / "demo" / "files").mkdir(parents=True)
    return SqliteDocumentStore(tmp_path)


@pytest.fixture
def facts(tmp_path: Path) -> SqliteFactStore:
    return SqliteFactStore(tmp_path)


def imported(documents: SqliteDocumentStore, name: str) -> list[int]:
    """Import a document with two fragments; return their ids."""
    document = documents.add(DEMO, DocumentFileName(name), NOW)
    documents.complete(DEMO, document.id, sample_fragments(), "{}")
    return [s.id for s in documents.fragments(DEMO, document.id, FragmentFilter(), 0, 50)]


def vigy(first: int, second: int) -> Proposal:
    def line(key: str, attribute: str, value: object, fragment: int) -> ProposedFactLine:
        return ProposedFactLine(EntityRef(key=key), attribute, value, fragment)  # type: ignore[arg-type]

    return Proposal(
        entities=(
            ProposedEntity("cons", "consultation", "Vigy"),
            ProposedEntity("deadline", "milestone", "Submission deadline"),
        ),
        facts=(
            line("cons", "buyer", "Commune de Vigy", first),
            ProposedFactLine(
                EntityRef(key="cons"), "estimated_amount", 47500.0, first, "HT", "47 500,00 € HT"
            ),
            line("deadline", "kind", "submission_deadline", second),
        ),
        relations=(
            ProposedRelation(
                "HAS_MILESTONE", EntityRef(key="cons"), EntityRef(key="deadline"), second
            ),
        ),
    )


def test_reading_never_creates_the_database(facts: SqliteFactStore, tmp_path: Path) -> None:
    assert facts.bound_profile(DEMO) is None
    assert facts.entity_types(DEMO, {1}) == {}
    assert facts.existing_fragments(DEMO, {1}) == set()
    assert facts.fact_sources(DEMO, {1}) == set()
    assert facts.count_entities(DEMO, FactFilter()) == 0
    assert facts.entities(DEMO, FactFilter(), 0, 20) == []
    assert facts.entity_count(DEMO) == 0
    assert not (tmp_path / "demo" / "db.sqlite").exists()


def test_bind_profile_creates_the_database_and_replaces_the_binding(
    facts: SqliteFactStore, tmp_path: Path
) -> None:
    (tmp_path / "demo" / "files").mkdir(parents=True)
    facts.bind_profile(DEMO, ProfileBinding("architecture", 1))
    assert (tmp_path / "demo" / "db.sqlite").exists()
    assert facts.bound_profile(DEMO) == ProfileBinding("architecture", 1)
    facts.bind_profile(DEMO, TENDER)
    assert facts.bound_profile(DEMO) == TENDER
    assert facts.entity_count(DEMO) == 0


def test_entity_count_counts_every_entity(
    documents: SqliteDocumentStore, facts: SqliteFactStore
) -> None:
    first, second = imported(documents, "rc.pdf")
    facts.write(DEMO, TENDER, RunInfo(NOW), vigy(first, second))
    assert facts.entity_count(DEMO) == 2


def test_write_stores_a_run_its_entities_facts_and_relations(
    documents: SqliteDocumentStore, facts: SqliteFactStore
) -> None:
    first, second = imported(documents, "rc.pdf")
    assert facts.existing_fragments(DEMO, {first, second, 999}) == {first, second}
    result = facts.write(DEMO, TENDER, RunInfo(NOW, "claude", "1.2", "note"), vigy(first, second))
    assert facts.bound_profile(DEMO) == TENDER
    cons, deadline = result.entity_ids["cons"], result.entity_ids["deadline"]
    assert facts.entity_types(DEMO, {cons, deadline, 999}) == {
        cons: "consultation",
        deadline: "milestone",
    }
    [consultation, milestone] = facts.entities(DEMO, FactFilter(), 0, 20)
    assert (consultation.entity.label, consultation.entity.run_id) == ("Vigy", result.run_id)
    assert [(f.attribute, f.value, f.unit, f.raw_text) for f in consultation.facts] == [
        ("buyer", "Commune de Vigy", None, None),
        ("estimated_amount", 47500.0, "HT", "47 500,00 € HT"),
    ]
    assert consultation.facts[0].created_at == NOW
    assert {f.document_name for f in consultation.facts} == {"rc.pdf"}
    [relation] = consultation.relations
    assert (relation.type, relation.target_id, relation.fragment_id) == (
        "HAS_MILESTONE",
        deadline,
        second,
    )
    assert milestone.relations == ()
    statuses = {
        consultation.entity.status,
        *(f.status for f in consultation.facts),
        relation.status,
    }
    assert statuses == {FactStatus.PROPOSED}


def test_a_write_binds_the_project_to_its_version(
    documents: SqliteDocumentStore, facts: SqliteFactStore
) -> None:
    first, second = imported(documents, "rc.pdf")
    facts.write(DEMO, TENDER, RunInfo(NOW), vigy(first, second))
    facts.write(DEMO, ProfileBinding("tender", 3), RunInfo(NOW), vigy(first, second))
    assert facts.bound_profile(DEMO) == ProfileBinding("tender", 3)


def test_fact_sources_leave_rejected_facts_out(
    documents: SqliteDocumentStore, facts: SqliteFactStore, tmp_path: Path
) -> None:
    first, second = imported(documents, "rc.pdf")
    result = facts.write(DEMO, TENDER, RunInfo(NOW), vigy(first, second))
    cons, deadline = result.entity_ids["cons"], result.entity_ids["deadline"]
    assert facts.fact_sources(DEMO, {cons}) == {
        FactSource(cons, "buyer", first),
        FactSource(cons, "estimated_amount", first),
    }
    with sqlite3.connect(tmp_path / "demo" / "db.sqlite") as db:  # what the UI will do
        db.execute("UPDATE fact SET status = 'rejected' WHERE attribute = 'buyer'")
    assert facts.fact_sources(DEMO, {cons, deadline}) == {
        FactSource(cons, "estimated_amount", first),
        FactSource(deadline, "kind", second),
    }


def test_entities_filter_and_paginate(
    documents: SqliteDocumentStore, facts: SqliteFactStore
) -> None:
    first, second = imported(documents, "rc.pdf")
    facts.write(DEMO, TENDER, RunInfo(NOW), vigy(first, second))
    facts.write(DEMO, TENDER, RunInfo(NOW), vigy(first, second))
    assert facts.count_entities(DEMO, FactFilter()) == 4
    assert [e.entity.id for e in facts.entities(DEMO, FactFilter(), 1, 2)] == [2, 3]
    milestones = FactFilter(entity_type="milestone")
    assert facts.count_entities(DEMO, milestones) == 2
    by_attribute = FactFilter(attribute="buyer")
    assert facts.count_entities(DEMO, by_attribute) == 2
    [found, _] = facts.entities(DEMO, by_attribute, 0, 20)
    assert [f.attribute for f in found.facts] == ["buyer"]
    assert len(found.relations) == 1  # relations are not filtered by attribute
    validated = FactFilter(status=FactStatus.VALIDATED)
    assert facts.count_entities(DEMO, validated) == 0
    assert facts.entities(DEMO, validated, 0, 20) == []


def test_a_cited_document_cannot_be_deleted_or_reimported(
    documents: SqliteDocumentStore, facts: SqliteFactStore
) -> None:
    first, second = imported(documents, "rc.pdf")
    imported(documents, "cctp.pdf")
    facts.write(DEMO, TENDER, RunInfo(NOW), vigy(first, second))
    [rc, cctp] = documents.list(DEMO)
    with pytest.raises(
        DocumentCitedError, match=r"^Document rc\.pdf has 4 facts: delete them first$"
    ):
        documents.delete(DEMO, rc.id)
    with pytest.raises(DocumentCitedError, match=r"Document rc\.pdf has 4 facts"):
        documents.restart(DEMO, rc.id)
    assert documents.get(DEMO, rc.id) == rc  # nothing changed
    documents.restart(DEMO, cctp.id)  # a document with no cited fragment is unaffected
    documents.fail(DEMO, cctp.id, "x")
    documents.delete(DEMO, cctp.id)


def test_a_version_5_database_gets_the_fact_tables_and_keeps_its_documents(
    documents: SqliteDocumentStore, tmp_path: Path
) -> None:
    path = tmp_path / "demo" / "db.sqlite"
    with sqlite3.connect(path) as db:  # what a core knowing migrations 1 to 5 created
        for migration in MIGRATIONS[:5]:
            for statement in migration:
                db.execute(statement)
        db.execute(
            "INSERT INTO document (id, file_name, status, imported_at)"
            " VALUES (1, 'rc.pdf', 'imported', ?)",
            (NOW.isoformat(),),
        )
        db.execute(
            "INSERT INTO fragment (id, document_id, position, text, headings, pages, item_refs)"
            " VALUES (7, 1, 0, 'Le délai', '[]', '[2]', '[]')"
        )
        db.execute("PRAGMA user_version = 5")
    before = documents.list(DEMO)
    assert [(d.id, d.fragment_count) for d in before] == [(1, 1)]
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 10
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
        rows = db.execute("SELECT id, document_id, text FROM fragment").fetchall()
    assert {"project_profile", "run", "entity", "fact", "relation"} <= tables
    assert rows == [(7, 1, "Le délai")]


def test_a_review_stores_statuses_dates_and_notes(
    documents: SqliteDocumentStore, facts: SqliteFactStore
) -> None:
    first, second = imported(documents, "rc.pdf")
    result = facts.write(DEMO, TENDER, RunInfo(NOW), vigy(first, second))
    cons, deadline = result.entity_ids["cons"], result.entity_ids["deadline"]
    stored = facts.entity(DEMO, cons)
    assert stored is not None
    buyer, amount = stored.facts
    [relation] = stored.relations
    assert (relation.target_label, buyer.document_name) == ("Submission deadline", "rc.pdf")
    later = datetime(2026, 12, 14, tzinfo=UTC)
    facts.apply_review(
        DEMO,
        Review(
            later,
            "wrong",
            facts=(StatusChange(buyer.id, FactStatus.REJECTED),),
            relations=(StatusChange(relation.id, FactStatus.REJECTED),),
            entities=(StatusChange(deadline, FactStatus.REJECTED),),
        ),
    )
    rejected = facts.fact(DEMO, buyer.id)
    assert rejected is not None
    assert (rejected.status, rejected.reviewed_at, rejected.review_note) == (
        FactStatus.REJECTED,
        later,
        "wrong",
    )
    untouched = facts.fact(DEMO, amount.id)
    assert untouched is not None
    assert (untouched.status, untouched.reviewed_at) == (FactStatus.PROPOSED, None)
    reviewed = facts.relation(DEMO, relation.id)
    assert reviewed is not None
    assert (reviewed.status, reviewed.review_note) == (FactStatus.REJECTED, "wrong")
    assert [r.id for r in facts.relations_of(DEMO, deadline)] == [relation.id]
    assert facts.status_counts(DEMO) == [
        StatusCount("consultation", FactStatus.PROPOSED, 1),
        StatusCount("milestone", FactStatus.REJECTED, 1),
    ]
    assert facts.fact(DEMO, 999) is None
    assert facts.relation(DEMO, 999) is None
    assert facts.entity(DEMO, 999) is None


def test_a_validated_entity_with_a_new_fact_is_proposed_again(
    documents: SqliteDocumentStore, facts: SqliteFactStore
) -> None:
    first, second = imported(documents, "rc.pdf")
    cons = facts.write(DEMO, TENDER, RunInfo(NOW), vigy(first, second)).entity_ids["cons"]
    facts.apply_review(DEMO, Review(NOW, entities=(StatusChange(cons, FactStatus.VALIDATED),)))
    more = Proposal(facts=(ProposedFactLine(EntityRef(entity_id=cons), "title", "MOE", second),))
    facts.write(DEMO, TENDER, RunInfo(NOW), more)
    entity = facts.entity(DEMO, cons)
    assert entity is not None
    assert entity.entity.status is FactStatus.PROPOSED


def test_filters_by_run_document_and_text(
    documents: SqliteDocumentStore, facts: SqliteFactStore
) -> None:
    first, second = imported(documents, "rc.pdf")
    [other, _] = imported(documents, "cctp.pdf")
    result = facts.write(DEMO, TENDER, RunInfo(NOW, note="one"), vigy(first, second))
    cons, deadline = result.entity_ids["cons"], result.entity_ids["deadline"]
    later = facts.write(
        DEMO,
        TENDER,
        RunInfo(NOW, "claude", "2", "two"),
        Proposal(facts=(ProposedFactLine(EntityRef(entity_id=cons), "title", "Délai", other),)),
    )

    def ids(**filters: object) -> list[int]:
        fact_filter = FactFilter(**filters)  # type: ignore[arg-type]
        found = facts.entities(DEMO, fact_filter, 0, 50)
        assert facts.count_entities(DEMO, fact_filter) == len(found)
        return [item.entity.id for item in found]

    assert ids(run_id=later.run_id) == [cons]
    [only] = facts.entities(DEMO, FactFilter(run_id=later.run_id), 0, 50)
    assert [f.attribute for f in only.facts] == ["title"]
    assert ids(document_id=2) == [cons]
    assert ids(document_id=1) == [cons, deadline]
    assert ids(text="DELAI") == [cons]  # case and accents ignored, on values
    assert ids(text="submission") == [deadline]  # on labels
    assert ids(text="vigy", run_id=result.run_id) == [cons]
    assert ids(text="nothing") == []
    assert [(r.id, r.info.note) for r in facts.runs(DEMO)] == [
        (result.run_id, "one"),
        (later.run_id, "two"),
    ]


def test_a_version_6_database_gets_the_review_columns(tmp_path: Path) -> None:
    path = tmp_path / "demo" / "db.sqlite"
    path.parent.mkdir()
    with sqlite3.connect(path) as db:
        for statements in MIGRATIONS[:6]:
            for statement in statements:
                db.execute(statement)
        db.execute("PRAGMA user_version = 6")
    facts = SqliteFactStore(tmp_path)
    assert facts.runs(DEMO) == []
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 10
        for table in ("fact", "relation"):
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            assert {"reviewed_at", "review_note"} <= columns


def test_review_progress_counts_facts_and_relations_by_status(
    documents: SqliteDocumentStore, facts: SqliteFactStore
) -> None:
    assert facts.review_progress(DEMO) == ReviewProgress()  # no database yet
    first, second = imported(documents, "rc.pdf")
    result = facts.write(DEMO, TENDER, RunInfo(NOW), vigy(first, second))
    stored = facts.entity(DEMO, result.entity_ids["cons"])
    assert stored is not None
    buyer, amount = stored.facts
    [relation] = stored.relations
    facts.apply_review(
        DEMO,
        Review(
            NOW,
            None,
            facts=(
                StatusChange(buyer.id, FactStatus.VALIDATED),
                StatusChange(amount.id, FactStatus.REJECTED),
            ),
            relations=(StatusChange(relation.id, FactStatus.VALIDATED),),
        ),
    )
    progress = facts.review_progress(DEMO)
    assert progress == ReviewProgress(ReviewCounts(1, 1, 1), ReviewCounts(0, 1, 0))
    assert (progress.proposed, progress.reviewed, progress.total) == (1, 3, 4)
