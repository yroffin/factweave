"""Small Word documents built in the tests: just the parts docling and core read."""

import io
import zipfile
import zlib
from dataclasses import dataclass, field
from xml.sax.saxutils import escape, quoteattr

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml"
 ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml"
 ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
<Override PartName="/word/numbering.xml"
 ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>
</Types>"""

_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1"
 Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
 Target="word/document.xml"/>
</Relationships>"""

_DOCUMENT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1"
 Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"
 Target="styles.xml"/>
<Relationship Id="rId2"
 Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering"
 Target="numbering.xml"/>
</Relationships>"""

# The styles of the sample tender's template, reduced to what matters here.
STYLES = (
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
    '<w:name w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="TITLEPART"><w:name w:val="TITLE PART"/>'
    '<w:basedOn w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="TITLESECTION"><w:name w:val="TITLE SECTION"/>'
    '<w:basedOn w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="Heading1"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:numPr><w:numId w:val="4"/></w:numPr></w:pPr>'
    "</w:style>"
    '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="Heading2"/>'
    '<w:basedOn w:val="Normal"/><w:pPr><w:numPr><w:ilvl w:val="1"/><w:numId w:val="4"/>'
    "</w:numPr></w:pPr></w:style>"
    '<w:style w:type="paragraph" w:styleId="TM1"><w:name w:val="toc 1"/>'
    '<w:basedOn w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="TM2"><w:name w:val="toc 2"/>'
    '<w:basedOn w:val="Normal"/></w:style>'
    '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/>'
    '<w:tblPr><w:tblBorders><w:top w:val="single"/><w:bottom w:val="single"/>'
    "</w:tblBorders></w:tblPr></w:style>"
)


def level(ilvl: int, fmt: str, text: str, *, start: int = 1, extra: str = "") -> str:
    return (
        f'<w:lvl w:ilvl="{ilvl}"><w:start w:val="{start}"/><w:numFmt w:val="{fmt}"/>'
        f'<w:lvlText w:val="{text}"/>{extra}</w:lvl>'
    )


# numId 4: the clause scheme of the template ("1", "1.1"); numId 5: a lettered list.
NUMBERING = (
    '<w:abstractNum w:abstractNumId="74">'
    + level(0, "decimal", "%1", extra='<w:pStyle w:val="Heading1"/>')
    + level(1, "decimal", "%1.%2", extra='<w:pStyle w:val="Heading2"/>')
    + "</w:abstractNum>"
    '<w:abstractNum w:abstractNumId="9">' + level(0, "lowerLetter", "%1)") + "</w:abstractNum>"
    '<w:num w:numId="4"><w:abstractNumId w:val="74"/></w:num>'
    '<w:num w:numId="5"><w:abstractNumId w:val="9"/></w:num>'
)


def run(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def p(
    text: str = "",
    style: str | None = None,
    *,
    num: tuple[str, int] | None = None,
    bookmark: str | None = None,
    inner: str = "",
) -> str:
    properties = f'<w:pStyle w:val="{style}"/>' if style else ""
    if num is not None:
        properties += f'<w:numPr><w:ilvl w:val="{num[1]}"/><w:numId w:val="{num[0]}"/></w:numPr>'
    marks = (bookmark_start(bookmark), bookmark_end(bookmark)) if bookmark else ("", "")
    pr = f"<w:pPr>{properties}</w:pPr>" if properties else ""
    return f"<w:p>{pr}{marks[0]}{run(text) if text else ''}{inner}{marks[1]}</w:p>"


def bookmark_start(name: str) -> str:
    return f'<w:bookmarkStart w:id="{zlib.crc32(name.encode())}" w:name={quoteattr(name)}/>'


def bookmark_end(name: str) -> str:
    return f'<w:bookmarkEnd w:id="{zlib.crc32(name.encode())}"/>'


def field_runs(instruction: str) -> tuple[str, str]:
    """The runs opening a complex field (begin + instruction + separate) and closing it."""
    begin = (
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        f'<w:r><w:instrText xml:space="preserve">{escape(instruction)}</w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
    )
    return begin, '<w:r><w:fldChar w:fldCharType="end"/></w:r>'


def toc(instruction: str, entries: list[tuple[str, str, str]]) -> str:
    """A TOC field whose entries are (entry style, target bookmark, text)."""
    begin, end = field_runs(instruction)
    paragraphs = []
    for index, (style, bookmark, text) in enumerate(entries):
        ref_begin, ref_end = field_runs(f"PAGEREF {bookmark} \\h")
        inner = (begin if index == 0 else "") + run(text) + ref_begin + run("1") + ref_end
        if index == len(entries) - 1:
            inner += end
        paragraphs.append(f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>{inner}</w:p>')
    return "".join(paragraphs)


def table(rows: list[list[str]], *, borders: str | None = None, style: str | None = None) -> str:
    """A table of cells holding paragraphs; `borders` sets all table borders to it."""
    properties = f'<w:tblStyle w:val="{style}"/>' if style else ""
    if borders is not None:
        sides = "".join(
            f'<w:{side} w:val="{borders}"/>'
            for side in ("top", "left", "bottom", "right", "insideH", "insideV")
        )
        properties += f"<w:tblBorders>{sides}</w:tblBorders>"
    cells = "".join(
        "<w:tr>" + "".join(f"<w:tc>{cell or '<w:p/>'}</w:tc>" for cell in row) + "</w:tr>"
        for row in rows
    )
    return f"<w:tbl><w:tblPr>{properties}</w:tblPr>{cells}</w:tbl>"


@dataclass
class WordDocument:
    body: list[str] = field(default_factory=list)
    styles: str = STYLES
    numbering: str | None = NUMBERING

    def bytes(self) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as package:
            package.writestr("[Content_Types].xml", _CONTENT_TYPES)
            package.writestr("_rels/.rels", _RELS)
            package.writestr("word/_rels/document.xml.rels", _DOCUMENT_RELS)
            package.writestr(
                "word/document.xml",
                f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<w:document xmlns:w="{W_NS}"><w:body>{"".join(self.body)}</w:body></w:document>',
            )
            package.writestr(
                "word/styles.xml", f'<w:styles xmlns:w="{W_NS}">{self.styles}</w:styles>'
            )
            if self.numbering is not None:
                package.writestr(
                    "word/numbering.xml",
                    f'<w:numbering xmlns:w="{W_NS}">{self.numbering}</w:numbering>',
                )
        return output.getvalue()


def sample_tender() -> WordDocument:
    """The layout of the sample tender: part and section titles listed by a global TOC,
    clauses in a borderless table listed by a TOC scoped to the section."""
    return WordDocument(
        [
            bookmark_start("ALL"),
            toc(
                'TOC \\b "ALL" \\t "TITLE PART;1;TITLE SECTION;2"',
                [("TM1", "_Toc1", "FIRST PART"), ("TM2", "_Toc2", "Section I - Instructions")],
            ),
            p("FIRST PART - Procedures", "TITLEPART", bookmark="_Toc1"),
            p("Section I - Instructions", "TITLESECTION", bookmark="_Toc2"),
            toc(
                'TOC \\b "SECTION1" \\t "Heading1;2"',
                [("TM2", "_Toc3", "Scope"), ("TM2", "_Toc4", "Documents of the bid")],
            ),
            bookmark_start("SECTION1"),
            table(
                [
                    [
                        p("Scope", "Heading1", bookmark="_Toc3"),
                        p("The works are described.", "Heading2"),
                    ],
                    [
                        p("Documents of the bid", "Heading1", bookmark="_Toc4"),
                        p("The bid holds the following documents:", "Heading2")
                        + p("The bid form;", num=("5", 0))
                        + p("The price schedules.", num=("5", 0))
                        + p("A joint venture adds its agreement.", "Heading2"),
                    ],
                ],
                borders="none",
                style="TableGrid",
            ),
            bookmark_end("SECTION1"),
            p("Section II - Data sheet", "TITLESECTION", bookmark="_Toc5"),
            table([[p("IS 1.1"), p("Name of the employer:")]], style="TableGrid"),
            p("End of the data sheet."),
            bookmark_end("ALL"),
        ]
    )
