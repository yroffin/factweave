"""Normalization of Word documents before docling (change 0008, ADR 0007).

result_normalized_docx.json was recorded from docling-serve v1.42.0 with the import
options, for normalize_docx(sample_tender().bytes()) sent as tender.docx.
"""

import io
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx
from fakes import FakeConverter, FixedClock, InMemoryDocumentStore, InMemoryProjectRepository
from word_documents import (
    NUMBERING,
    STYLES,
    W_NS,
    WordDocument,
    level,
    p,
    sample_tender,
    table,
)

from factweave.application.documents import ImportDocument, ReimportDocument, UploadDocument
from factweave.application.progress import ImportProgressBoard
from factweave.domain.documents import ConversionProgress, DocumentFileName
from factweave.domain.projects import ProjectName
from factweave.infrastructure.docling_serve import SUBMIT_PATH, DoclingServeConverter
from factweave.infrastructure.filesystem_documents import FileSystemDocumentFiles
from factweave.infrastructure.word_normalization import (
    BODY_STYLE_ID,
    WordNormalizingConverter,
    normalize_docx,
)

W = f"{{{W_NS}}}"
RESPONSES = Path(__file__).parent / "docling_responses"
DOCX = DocumentFileName("tender.docx")


def normalized(document: WordDocument) -> ET.Element:
    """The body of the normalized document."""
    content = normalize_docx(document.bytes())
    xml = zipfile.ZipFile(io.BytesIO(content)).read("word/document.xml")
    body = ET.fromstring(xml).find(f"{W}body")
    assert body is not None
    return body


def paragraphs(body: ET.Element) -> list[tuple[str, str, str | None]]:
    """(text, style, outline level) of every paragraph with text, in order."""
    found = []
    for paragraph in body.iter(f"{W}p"):
        text = "".join(t.text or "" for t in paragraph.iter(f"{W}t"))
        if not text:
            continue
        style = paragraph.find(f"{W}pPr/{W}pStyle")
        outline = paragraph.find(f"{W}pPr/{W}outlineLvl")
        found.append(
            (
                text,
                style.get(f"{W}val", "") if style is not None else "",
                outline.get(f"{W}val") if outline is not None else None,
            )
        )
    return found


def texts(body: ET.Element) -> list[str]:
    return [text for text, _, _ in paragraphs(body)]


def style_of(body: ET.Element, text: str) -> tuple[str, str | None]:
    matches = [(style, outline) for found, style, outline in paragraphs(body) if found == text]
    assert len(matches) == 1, text
    return matches[0]


def num_id(body: ET.Element, text: str) -> str | None:
    for paragraph in body.iter(f"{W}p"):
        if "".join(t.text or "" for t in paragraph.iter(f"{W}t")) == text:
            element = paragraph.find(f"{W}pPr/{W}numPr/{W}numId")
            return element.get(f"{W}val") if element is not None else None
    raise AssertionError(text)


# ---------------------------------------------------------------- numbering


def test_style_numbering_is_written_as_text_and_restarts_after_each_article() -> None:
    body = normalized(
        WordDocument(
            [
                p("Scope", "Heading1"),
                p("The works are described.", "Heading2"),
                p("The site is visited.", "Heading2"),
                p("Documents", "Heading1"),
                p("The bid holds documents.", "Heading2"),
            ]
        )
    )
    assert texts(body) == [
        "1 Scope",
        "1.1 The works are described.",
        "1.2 The site is visited.",
        "2 Documents",
        "2.1 The bid holds documents.",
    ]
    assert num_id(body, "1.1 The works are described.") == "0"  # docling numbers no more


def test_numbering_follows_formats_start_restart_and_overrides() -> None:
    styles = STYLES + "".join(
        f'<w:style w:type="paragraph" w:styleId="{name}"><w:name w:val="{name}"/>'
        f'<w:pPr><w:numPr><w:ilvl w:val="{ilvl}"/><w:numId w:val="{num}"/></w:numPr></w:pPr>'
        "</w:style>"
        for name, num, ilvl in [("Part", "7", 0), ("Clause", "7", 1), ("Again", "8", 0)]
    )
    numbering = (
        NUMBERING
        + '<w:abstractNum w:abstractNumId="20">'
        + level(0, "upperRoman", "%1.", start=3)
        + level(1, "lowerLetter", "%1-%2)", extra='<w:lvlRestart w:val="0"/>')
        + "</w:abstractNum>"
        '<w:num w:numId="7"><w:abstractNumId w:val="20"/></w:num>'
        '<w:num w:numId="8"><w:abstractNumId w:val="20"/>'
        '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>'
    )
    body = normalized(
        WordDocument(
            [
                p("Alpha", "Part"),
                p("one", "Clause"),
                p("Beta", "Part"),
                p("two", "Clause"),  # lvlRestart 0: the letters go on
                p("Gamma", "Again"),  # startOverride: the list starts again at I
            ],
            styles=styles,
            numbering=numbering,
        )
    )
    assert texts(body) == ["III. Alpha", "III-a) one", "IV. Beta", "IV-b) two", "I. Gamma"]


def test_list_items_keep_their_numbering_for_docling() -> None:
    body = normalized(
        WordDocument([p("The bid form;", num=("5", 0)), p("The prices.", num=("5", 0))])
    )
    assert texts(body) == ["The bid form;", "The prices."]
    assert num_id(body, "The bid form;") == "5"


# ---------------------------------------------------------------- headings from TOCs


def test_titles_listed_by_tocs_become_headings_with_scoped_tocs_shifted() -> None:
    body = normalized(sample_tender())
    assert style_of(body, "FIRST PART - Procedures") == ("FactweaveHeading1", "0")
    assert style_of(body, "Section I - Instructions") == ("FactweaveHeading2", "1")
    # Listed by the TOC of Section I at level 2, below the section title (level 2).
    assert style_of(body, "1 Scope") == ("FactweaveHeading4", "3")
    # Listed by the global TOC's \t switch only (no entry points at it).
    assert style_of(body, "Section II - Data sheet") == ("FactweaveHeading2", "1")


def test_a_heading_style_a_scoped_toc_does_not_list_becomes_body_text() -> None:
    body = normalized(sample_tender())
    assert style_of(body, "1.1 The works are described.") == (BODY_STYLE_ID, "9")
    assert "2.2 A joint venture adds its agreement." in texts(body)


def test_a_heading_style_used_for_a_list_item_is_no_heading() -> None:
    document = sample_tender()
    document.body.insert(-1, p("A heading style on a list item.", "Heading1", num=("5", 0)))
    body = normalized(document)
    assert style_of(body, "A heading style on a list item.") == (BODY_STYLE_ID, "9")
    assert num_id(body, "A heading style on a list item.") == "5"  # still a list item


def test_a_style_listed_by_another_toc_is_a_heading_below_the_current_section() -> None:
    document = sample_tender()
    document.body[-2:-2] = [p("Evaluation", "Heading1"), p("Criteria are applied.")]
    body = normalized(document)
    # Section II has no TOC of its own: Heading1 takes its smallest level (2) in the
    # other TOCs, below "Section II" (level 2).
    assert style_of(body, "3 Evaluation") == ("FactweaveHeading4", "3")


def test_without_a_toc_docling_decides_the_headings() -> None:
    body = normalized(WordDocument([p("Scope", "Heading1"), p("Section", "TITLESECTION")]))
    assert style_of(body, "1 Scope") == ("Heading1", None)
    assert style_of(body, "Section") == ("TITLESECTION", None)


# ---------------------------------------------------------------- layout tables


def test_a_borderless_table_holding_headings_is_replaced_by_its_paragraphs() -> None:
    body = normalized(sample_tender())
    assert texts(body)[6:12] == [
        "1 Scope",
        "1.1 The works are described.",
        "2 Documents of the bid",
        "2.1 The bid holds the following documents:",
        "The bid form;",
        "The price schedules.",
    ]
    # The bordered data sheet table stays a table.
    assert len(list(body.iter(f"{W}tbl"))) == 1


def test_borderless_tables_without_headings_and_bordered_tables_stay() -> None:
    body = normalized(
        WordDocument(
            [
                table([[p("Lot"), p("Amount")]], borders="none"),
                table([[p("Scope", "Heading1"), p("Text")]], borders="single"),
                table([[p("Scope", "Heading1"), p("Text")]], style="TableGrid"),
            ]
        )
    )
    assert len(list(body.iter(f"{W}tbl"))) == 3


def test_a_heading_table_with_no_border_at_all_is_unwrapped() -> None:
    body = normalized(WordDocument([table([[p("Scope", "Heading1"), p("Text")]])]))
    assert list(body.iter(f"{W}tbl")) == []
    assert texts(body) == ["1 Scope", "Text"]


# ---------------------------------------------------------------- files


def test_other_formats_and_unreadable_word_files_are_sent_unchanged() -> None:
    inner = FakeConverter()
    converter = WordNormalizingConverter(inner)
    converter.convert(DocumentFileName("tender.pdf"), b"%PDF")
    converter.convert(DOCX, b"not a zip")
    broken = io.BytesIO()
    with zipfile.ZipFile(broken, "w") as package:
        package.writestr("word/document.xml", "<w:document")
    converter.convert(DOCX, broken.getvalue())
    assert [content for _, content in inner.calls] == [b"%PDF", b"not a zip", broken.getvalue()]


def test_the_progress_reaches_the_wrapped_converter() -> None:
    inner = FakeConverter()
    seen: list[ConversionProgress] = []
    inner.steps.append(seen.append)
    progress = NoProgress()
    WordNormalizingConverter(inner).convert(DOCX, b"not a zip", progress)
    assert seen == [progress]


class NoProgress:
    def waiting(self, queue_position: int | None) -> None:
        pass

    def converting(self) -> None:
        pass


def test_namespaces_declared_by_the_original_are_kept() -> None:
    document = WordDocument([p("Text")])
    original = document.bytes()
    package = zipfile.ZipFile(io.BytesIO(original))
    xml = (
        package.read("word/document.xml")
        .decode()
        .replace(
            f'xmlns:w="{W_NS}"',
            f'xmlns:w="{W_NS}" xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'
            ' xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
            ' mc:Ignorable="w14"',
        )
    )
    rebuilt = io.BytesIO()
    with zipfile.ZipFile(rebuilt, "w") as output:
        for info in package.infolist():
            data = xml if info.filename == "word/document.xml" else package.read(info)
            output.writestr(info, data)
    content = normalize_docx(rebuilt.getvalue())
    head = zipfile.ZipFile(io.BytesIO(content)).read("word/document.xml").decode()[:400]
    assert 'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"' in head
    assert 'mc:Ignorable="w14"' in head


def test_the_stored_original_is_unchanged_after_import_and_reimport(tmp_path: Path) -> None:
    project = ProjectName("demo")
    store = InMemoryDocumentStore()
    files = FileSystemDocumentFiles(tmp_path)
    inner = FakeConverter()
    importer = ImportDocument(
        store, files, WordNormalizingConverter(inner), ImportProgressBoard(FixedClock())
    )
    upload = UploadDocument(InMemoryProjectRepository("demo"), store, files, FixedClock(), 10)
    original = sample_tender().bytes()

    document = upload.execute(project, DOCX.value, original)
    importer.execute(project, document)
    importer.execute(project, ReimportDocument(store).execute(project, document.id))

    assert files.read(project, DOCX) == original
    assert [content for _, content in inner.calls] == [normalize_docx(original)] * 2


def test_docling_reads_the_normalized_document_as_the_reader_sees_it() -> None:
    sent: list[bytes] = []
    task_id = json.loads((RESPONSES / "submit.json").read_text())["task_id"]

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == SUBMIT_PATH:
            sent.append(request.content)
            return httpx.Response(200, content=(RESPONSES / "submit.json").read_bytes())
        name = {
            f"/v1/status/poll/{task_id}": "poll_success.json",
            f"/v1/result/{task_id}": "result_normalized_docx.json",
        }[path]
        return httpx.Response(200, content=(RESPONSES / name).read_bytes())

    docling = DoclingServeConverter(
        "http://ingest:5001", transport=httpx.MockTransport(handle), sleep=lambda _: None
    )
    original = sample_tender().bytes()
    fragments = WordNormalizingConverter(docling).convert(DOCX, original).fragments

    assert normalize_docx(original) in sent[0]
    by_text = {f.text.rsplit("\n", 1)[-1]: f for f in fragments}
    clause = by_text["2.1 The bid holds the following documents:"]
    assert clause.headings == (
        "FIRST PART - Procedures",
        "Section I - Instructions",
        "2 Documents of the bid",
    )
    assert "- b) The price schedules." in [f.text.rsplit("\n", 1)[-1] for f in fragments]
    assert not any(" = " in f.text for f in fragments)  # no table triplets
    assert by_text["End of the data sheet."].headings == (
        "FIRST PART - Procedures",
        "Section II - Data sheet",
    )
