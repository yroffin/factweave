"""Normalize a Word document before docling reads it (ADR 0007).

docling's Word backend loses what a reader of the document sees when a template
numbers its clauses through styles, lays articles out in borderless tables and uses
custom styles for its titles. `core` therefore sends ingest a rewritten copy of every
.docx; the stored original is never changed. Rules (spec: docs/specs/documents.md):

1. Headings come from the document's tables of contents (TOC fields): which styles they
   list, at which level, within which bookmark. A paragraph found to be a heading gets
   a generated heading style and an outline level; inside a TOC's scope, a paragraph
   docling would take for a heading but that no TOC lists becomes body text.
2. Numbering that a style gives, or that a heading carries, is written as text, the way
   Word displays it, and switched off.
3. Borderless tables holding headings (layout tables) are replaced by their content.

Standard library only: the file comes from an upload, and Expat (2.4.1 or later)
refuses entity expansion attacks; no external entity is ever fetched.
"""

import io
import logging
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from factweave.domain.documents import (
    Conversion,
    ConversionProgress,
    DocumentConverter,
    DocumentFileName,
)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
DOCUMENT_PART = "word/document.xml"
STYLES_PART = "word/styles.xml"
NUMBERING_PART = "word/numbering.xml"
# A document part bigger than this is sent unchanged: guard against zip bombs.
MAX_PART_BYTES = 256 * 1024 * 1024
HEADING_STYLE_ID = "FactweaveHeading{level}"
BODY_STYLE_ID = "FactweaveBody"
MAX_LEVEL = 9  # OOXML outline levels 0-8 are headings 1-9
_BODY_OUTLINE = "9"  # OOXML: outline level 9 is body text
_NO_BORDER = {"none", "nil"}
_BORDER_SIDES = ("top", "left", "bottom", "right", "start", "end", "insideH", "insideV")

_log = logging.getLogger(__name__)


class WordNormalizingConverter:
    """A converter that normalizes .docx files before handing them to another one."""

    def __init__(self, converter: DocumentConverter) -> None:
        self._converter = converter

    def convert(
        self,
        file_name: DocumentFileName,
        content: bytes,
        progress: ConversionProgress | None = None,
    ) -> Conversion:
        if file_name.value.lower().endswith(".docx"):
            content = normalize_docx(content)
        return self._converter.convert(file_name, content, progress)


def normalize_docx(content: bytes) -> bytes:
    """The normalized copy of a .docx, or the content unchanged if it cannot be read."""
    try:
        return _normalize(content)
    except Exception:  # an unreadable file goes to docling as is, which reports it
        _log.warning("Word document sent without normalization", exc_info=True)
        return content


# ---------------------------------------------------------------- package


def _normalize(content: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        infos = package.infolist()
        names = {info.filename for info in infos}
        if DOCUMENT_PART not in names:
            raise ValueError("no word/document.xml")
        if any(info.file_size > MAX_PART_BYTES for info in infos):
            raise ValueError("a part of the document is too large")
        parts = {info.filename: package.read(info) for info in infos}

    document = _Xml.parse(parts[DOCUMENT_PART])
    styles = _Xml.parse(parts[STYLES_PART]) if STYLES_PART in parts else _Xml.empty("styles")
    numbering = _Numbering(
        _Xml.parse(parts[NUMBERING_PART]).root if NUMBERING_PART in parts else None
    )
    body = document.root.find(f"{W}body")
    if body is None:
        raise ValueError("no document body")

    _Normalizer(body, _Styles(styles.root), numbering).run()

    parts[DOCUMENT_PART] = document.serialize()
    parts[STYLES_PART] = styles.serialize()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as package:
        for info in infos:
            package.writestr(info, parts[info.filename])
    return output.getvalue()


@dataclass
class _Xml:
    """A parsed XML part that keeps the namespace prefixes of the original."""

    root: ET.Element
    namespaces: dict[str, str]

    @classmethod
    def parse(cls, data: bytes) -> "_Xml":
        namespaces: dict[str, str] = {}
        for _, (prefix, uri) in ET.iterparse(io.BytesIO(data), events=("start-ns",)):
            namespaces.setdefault(prefix, uri)
        for prefix, uri in namespaces.items():
            if prefix and not re.fullmatch(r"ns\d+", prefix):
                ET.register_namespace(prefix, uri)
        return cls(ET.fromstring(data), namespaces)

    @classmethod
    def empty(cls, tag: str) -> "_Xml":
        ET.register_namespace("w", W_NS)
        return cls(ET.Element(f"{W}{tag}"), {"w": W_NS})

    def serialize(self) -> bytes:
        text = ET.tostring(self.root, encoding="unicode")
        # ElementTree drops declarations no element uses; mc:Ignorable may name them.
        head_end = text.index(">")
        head = text[:head_end]
        missing = "".join(
            f' xmlns:{prefix}="{uri}"'
            for prefix, uri in self.namespaces.items()
            if prefix and f"xmlns:{prefix}=" not in head
        )
        if head.endswith("/"):
            head, closing = head[:-1], "/"
        else:
            closing = ""
        text = head + missing + closing + text[head_end:]
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n' + text).encode()


def _val(element: ET.Element | None, child: str | None = None) -> str | None:
    if element is not None and child is not None:
        element = element.find(f"{W}{child}")
    return None if element is None else element.get(f"{W}val")


def _int(value: str | None, default: int | None = None) -> int | None:
    try:
        return int(value) if value is not None else default
    except ValueError:
        return default


# ---------------------------------------------------------------- styles


@dataclass(frozen=True)
class _Style:
    style_id: str
    name: str
    based_on: str | None
    element: ET.Element


class _Styles:
    def __init__(self, root: ET.Element) -> None:
        self.root = root
        self._paragraph: dict[str, _Style] = {}
        self._table: dict[str, _Style] = {}
        self.default_paragraph: str | None = None
        for element in root.findall(f"{W}style"):
            style_id = element.get(f"{W}styleId")
            if not style_id:
                continue
            style = _Style(style_id, _val(element, "name") or "", _val(element, "basedOn"), element)
            kind = element.get(f"{W}type")
            if kind == "paragraph":
                self._paragraph[style_id] = style
                if element.get(f"{W}default") in {"1", "true", "on"}:
                    self.default_paragraph = style_id
            elif kind == "table":
                self._table[style_id] = style
        self._by_name = {s.name.lower(): s.style_id for s in self._paragraph.values()}

    def by_name(self, name: str) -> str | None:
        """The id of a paragraph style named so (TOC switches name styles)."""
        if name in self._paragraph:
            return name
        return self._by_name.get(name.lower())

    def name(self, style_id: str) -> str:
        style = self._paragraph.get(style_id)
        return style.name if style else style_id

    def chain(self, style_id: str | None, *, table: bool = False) -> Iterator[_Style]:
        styles = self._table if table else self._paragraph
        seen: set[str] = set()
        while style_id and style_id in styles and style_id not in seen:
            seen.add(style_id)
            style = styles[style_id]
            yield style
            style_id = style.based_on

    def numbering(self, style_id: str | None) -> tuple[str | None, int | None]:
        """(numId, ilvl) a style gives; both inherit through basedOn independently."""
        num_id: str | None = None
        ilvl: int | None = None
        for style in self.chain(style_id):
            num_pr = style.element.find(f"{W}pPr/{W}numPr")
            if num_pr is not None:
                num_id = num_id if num_id is not None else _val(num_pr, "numId")
                ilvl = ilvl if ilvl is not None else _int(_val(num_pr, "ilvl"))
        return num_id, ilvl

    def is_heading_for_docling(self, style_id: str | None) -> bool:
        """What docling takes for a heading: a style (or its base) named "heading",
        or an outline level 0-8 on a style that is not a title."""
        style = self._paragraph.get(style_id or "")
        if style is None:
            return False
        labels = [style.style_id, style.name]
        base = self._paragraph.get(style.based_on or "")
        if base is not None:
            labels += [base.style_id, base.name]
        if any("heading" in label.lower() for label in labels):
            return True
        outline = _int(_val(style.element.find(f".//{W}outlineLvl")))
        titled = any("title" in label.lower() for label in labels)
        return outline is not None and 0 <= outline < MAX_LEVEL and not titled

    def table_borders(self, style_id: str | None) -> dict[str, str]:
        borders: dict[str, str] = {}
        for style in self.chain(style_id, table=True):
            for side, value in _borders(style.element.find(f"{W}tblPr/{W}tblBorders")).items():
                borders.setdefault(side, value)
        return borders

    def add_generated(self) -> None:
        """The heading and body styles the normalization gives paragraphs."""
        existing = set(self._paragraph)
        wanted = [
            (HEADING_STYLE_ID.format(level=n), f"factweave heading {n}")
            for n in range(1, MAX_LEVEL + 1)
        ] + [(BODY_STYLE_ID, "factweave body")]
        for style_id, name in wanted:
            if style_id in existing:
                continue
            element = ET.SubElement(self.root, f"{W}style")
            element.set(f"{W}type", "paragraph")
            element.set(f"{W}customStyle", "1")
            element.set(f"{W}styleId", style_id)
            ET.SubElement(element, f"{W}name").set(f"{W}val", name)


def _borders(element: ET.Element | None) -> dict[str, str]:
    if element is None:
        return {}
    return {
        side: _val(element, side) or "none"
        for side in _BORDER_SIDES
        if element.find(f"{W}{side}") is not None
    }


# ---------------------------------------------------------------- numbering


@dataclass(frozen=True)
class _Level:
    start: int
    fmt: str
    text: str
    restart: int | None  # w:lvlRestart: restart after this (1-based) level; 0 never
    suffix: str
    style: str | None


class _Numbering:
    """Word list definitions and the counters Word keeps while it lays the text out."""

    def __init__(self, root: ET.Element | None) -> None:
        self._abstracts: dict[str, dict[int, _Level]] = {}
        self._style_links: dict[str, str] = {}
        self._nums: dict[str, tuple[str, dict[int, int]]] = {}
        self._counters: dict[str, list[int | None]] = {}
        self._started: set[str] = set()
        if root is None:
            return
        for abstract in root.findall(f"{W}abstractNum"):
            abstract_id = abstract.get(f"{W}abstractNumId") or ""
            levels: dict[int, _Level] = {}
            for lvl in abstract.findall(f"{W}lvl"):
                ilvl = _int(lvl.get(f"{W}ilvl"))
                if ilvl is None:
                    continue
                levels[ilvl] = _Level(
                    start=_int(_val(lvl, "start"), 1) or 0,
                    fmt=_val(lvl, "numFmt") or "decimal",
                    text=_val(lvl, "lvlText") or "",
                    restart=_int(_val(lvl, "lvlRestart")),
                    suffix=_val(lvl, "suff") or "tab",
                    style=_val(lvl, "pStyle"),
                )
            self._abstracts[abstract_id] = levels
            link = _val(abstract, "numStyleLink")
            if link:
                self._style_links[abstract_id] = link
        for num in root.findall(f"{W}num"):
            num_id = num.get(f"{W}numId") or ""
            overrides: dict[int, int] = {}
            for override in num.findall(f"{W}lvlOverride"):
                ilvl = _int(override.get(f"{W}ilvl"))
                start = _int(_val(override, "startOverride"))
                if ilvl is not None and start is not None:
                    overrides[ilvl] = start
            self._nums[num_id] = (_val(num, "abstractNumId") or "", overrides)

    def resolve(self, num_id: str, styles: _Styles) -> str | None:
        """The abstract definition of a list, through one numStyleLink hop."""
        if num_id not in self._nums:
            return None
        abstract_id = self._nums[num_id][0]
        link = self._style_links.get(abstract_id)
        if link is not None:
            linked_num, _ = styles.numbering(link)
            if linked_num is not None and linked_num in self._nums:
                abstract_id = self._nums[linked_num][0]
        return abstract_id if abstract_id in self._abstracts else None

    def level_of_style(self, num_id: str, style_id: str | None, styles: _Styles) -> int | None:
        abstract_id = self.resolve(num_id, styles)
        if abstract_id is None or style_id is None:
            return None
        for ilvl, level in self._abstracts[abstract_id].items():
            if level.style == style_id:
                return ilvl
        return None

    def advance(self, num_id: str, ilvl: int, styles: _Styles) -> str | None:
        """Count one paragraph of a list; its marker as Word displays it, if any."""
        abstract_id = self.resolve(num_id, styles)
        if abstract_id is None:
            return None
        levels = self._abstracts[abstract_id]
        if ilvl not in levels:
            return None
        overrides = self._nums[num_id][1]
        counters = self._counters.setdefault(abstract_id, [None] * MAX_LEVEL)
        if num_id not in self._started:
            self._started.add(num_id)
            for overridden in overrides:
                if 0 <= overridden < MAX_LEVEL:
                    counters[overridden] = None
        current = counters[ilvl]
        counters[ilvl] = overrides.get(ilvl, levels[ilvl].start) if current is None else current + 1
        for deeper in range(ilvl + 1, MAX_LEVEL):
            restart = levels[deeper].restart if deeper in levels else None
            if restart is None or (restart != 0 and ilvl < restart):
                counters[deeper] = None
        return self._marker(levels, counters, ilvl)

    @staticmethod
    def _marker(levels: dict[int, _Level], counters: list[int | None], ilvl: int) -> str:
        level = levels[ilvl]
        if level.fmt == "none":
            return ""

        def number(match: re.Match[str]) -> str:
            index = int(match.group(1)) - 1
            if index not in levels:
                return ""
            value = counters[index]
            if value is None:  # Word shows a missing upper level at its start
                value = levels[index].start
            return _format_number(value, levels[index].fmt)

        return re.sub(r"%([1-9])", number, level.text)


def _format_number(value: int, fmt: str) -> str:
    if fmt in {"lowerLetter", "upperLetter"}:
        letter = chr(ord("a") + (value - 1) % 26) * ((value - 1) // 26 + 1) if value > 0 else ""
        return letter.upper() if fmt == "upperLetter" else letter
    if fmt in {"lowerRoman", "upperRoman"}:
        roman = _roman(value)
        return roman if fmt == "upperRoman" else roman.lower()
    if fmt == "decimalZero":
        return f"{value:02d}"
    return str(value)  # decimal, and the formats Word renders with digits by default


def _roman(value: int) -> str:
    numerals = [
        (1000, "M"),
        (900, "CM"),
        (500, "D"),
        (400, "CD"),
        (100, "C"),
        (90, "XC"),
        (50, "L"),
        (40, "XL"),
        (10, "X"),
        (9, "IX"),
        (5, "V"),
        (4, "IV"),
        (1, "I"),
    ]
    out = ""
    for amount, numeral in numerals:
        while value >= amount:
            out += numeral
            value -= amount
    return out


# ---------------------------------------------------------------- tables of contents


@dataclass
class _Toc:
    """A TOC field: the styles it lists (local levels) and the paragraphs it covers."""

    first: int
    last: int
    levels: dict[str, int] = field(default_factory=dict)
    base: int = 0

    def covers(self, index: int) -> bool:
        return self.first <= index <= self.last

    def encloses(self, other: "_Toc") -> bool:
        return (self.first, self.last) != (other.first, other.last) and (
            self.first <= other.first and other.last <= self.last
        )


@dataclass
class _Field:
    first: int
    instruction: str = ""


_TOC_ENTRY = re.compile(r"^(?:toc|tm)\s*(\d)$", re.IGNORECASE)
_PAGEREF = re.compile(r"PAGEREF\s+(\S+)")


class _Normalizer:
    def __init__(self, body: ET.Element, styles: _Styles, numbering: _Numbering) -> None:
        self._body = body
        self._styles = styles
        self._numbering = numbering
        self._parents = {child: parent for parent in body.iter() for child in parent}
        self._parents[body] = body
        self._paragraphs = list(body.iter(f"{W}p"))
        self._index = {p: i for i, p in enumerate(self._paragraphs)}

    def run(self) -> None:
        styles = [self._style_of(p) for p in self._paragraphs]
        levels, bodies = self._classify(styles)
        self._write_numbering(styles, levels, bodies)
        for index, level in levels.items():
            self._make_heading(self._paragraphs[index], level)
        for index in bodies:
            self._make_body(self._paragraphs[index])
        if levels or bodies:
            self._styles.add_generated()
        self._unwrap_layout_tables(set(levels) | self._docling_headings(styles, bodies))

    # -------------------------------------------------- reading

    def _style_of(self, paragraph: ET.Element) -> str | None:
        return _val(paragraph.find(f"{W}pPr"), "pStyle") or self._styles.default_paragraph

    @staticmethod
    def _has_text(paragraph: ET.Element) -> bool:
        return any((text.text or "").strip() for text in paragraph.iter(f"{W}t"))

    def _paragraph_of(self, element: ET.Element) -> ET.Element | None:
        while element is not self._body:
            if element.tag == f"{W}p":
                return element
            element = self._parents[element]
        return None

    def _scan(
        self,
    ) -> tuple[dict[str, tuple[int, int]], list[tuple[_Field, int]], dict[int, set[str]]]:
        """Bookmark ranges, TOC fields (with their last paragraph) and page references."""
        starts: dict[str, tuple[str, int]] = {}
        bookmarks: dict[str, tuple[int, int]] = {}
        fields: list[_Field] = []
        tocs: list[tuple[_Field, int]] = []
        references: dict[int, set[str]] = {}
        seen = 0
        for element in self._body.iter():
            tag = element.tag
            if tag == f"{W}p":
                seen += 1
                continue
            if tag not in {
                f"{W}bookmarkStart",
                f"{W}bookmarkEnd",
                f"{W}fldChar",
                f"{W}instrText",
                f"{W}fldSimple",
                f"{W}hyperlink",
            }:
                continue
            paragraph = self._paragraph_of(element)
            here = self._index[paragraph] if paragraph is not None else seen
            if tag == f"{W}bookmarkStart":
                starts[element.get(f"{W}id") or ""] = (element.get(f"{W}name") or "", here)
            elif tag == f"{W}bookmarkEnd":
                start = starts.pop(element.get(f"{W}id") or "", None)
                if start is not None:
                    last = here if paragraph is not None else seen - 1
                    bookmarks.setdefault(start[0], (start[1], max(start[1], last)))
            elif tag == f"{W}fldChar":
                kind = element.get(f"{W}fldCharType")
                if kind == "begin":
                    fields.append(_Field(here))
                elif kind == "end" and fields:
                    self._close(fields.pop(), here, tocs, references)
            elif tag == f"{W}instrText" and fields:
                fields[-1].instruction += element.text or ""
            elif tag == f"{W}fldSimple":
                simple = _Field(here, element.get(f"{W}instr") or "")
                self._close(simple, here, tocs, references)
            elif tag == f"{W}hyperlink" and element.get(f"{W}anchor"):
                references.setdefault(here, set()).add(element.get(f"{W}anchor") or "")
        return bookmarks, tocs, references

    @staticmethod
    def _close(
        done: _Field, here: int, tocs: list[tuple[_Field, int]], references: dict[int, set[str]]
    ) -> None:
        instruction = done.instruction.strip()
        if instruction.startswith("TOC"):
            tocs.append((done, here))
        page_ref = _PAGEREF.match(instruction)
        if page_ref:
            references.setdefault(done.first, set()).add(page_ref.group(1))

    def _tocs(self, styles: list[str | None]) -> list[_Toc]:
        bookmarks, fields, references = self._scan()
        everything = (0, len(self._paragraphs) - 1)
        tocs: list[_Toc] = []
        for toc_field, last in fields:
            instruction = toc_field.instruction
            scope = re.search(r'\\b\s+"?([^"\\\s]+)', instruction)
            first, end = bookmarks.get(scope.group(1), everything) if scope else everything
            toc = _Toc(first, end)
            votes: dict[str, dict[int, int]] = {}
            for index in range(toc_field.first, last + 1):
                entry = _TOC_ENTRY.match(
                    self._styles.name(styles[index] or "")
                ) or _TOC_ENTRY.match(styles[index] or "")
                if not entry:
                    continue
                for bookmark in references.get(index, ()):
                    if bookmark in bookmarks:
                        target = styles[bookmarks[bookmark][0]]
                        if target:
                            counts = votes.setdefault(target, {})
                            level = int(entry.group(1))
                            counts[level] = counts.get(level, 0) + 1
            for style_id, counts in votes.items():
                toc.levels[style_id] = min(counts, key=lambda lv: (-counts[lv], lv))
            for style_id, level in self._switch_levels(instruction).items():
                toc.levels.setdefault(style_id, level)
            if toc.levels:
                tocs.append(toc)
        return tocs

    def _switch_levels(self, instruction: str) -> dict[str, int]:
        levels: dict[str, int] = {}
        listed = re.search(r'\\t\s+"([^"]*)"', instruction)
        if listed:
            items = [item.strip() for item in listed.group(1).split(";")]
            index = 0
            while index < len(items):
                style_id = self._styles.by_name(items[index]) if items[index] else None
                level = _int(items[index + 1]) if index + 1 < len(items) else None
                step = 2 if level is not None else 1
                if style_id is not None:
                    levels[style_id] = level or 1
                index += step
        outline = re.search(r'\\o\s+"(\d)-(\d)"', instruction)
        if outline:
            for level in range(int(outline.group(1)), int(outline.group(2)) + 1):
                style_id = self._styles.by_name(f"heading {level}")
                if style_id is not None:
                    levels.setdefault(style_id, level)
        return levels

    # -------------------------------------------------- rule 1: headings

    def _classify(self, styles: list[str | None]) -> tuple[dict[int, int], set[int]]:
        """Heading levels by paragraph index, and the paragraphs made body text."""
        tocs = sorted(self._tocs(styles), key=lambda t: t.first - t.last)  # outer first
        if not tocs:
            return {}, set()
        containing = [[t for t in tocs if t.covers(i)] for i in range(len(styles))]
        for i in range(len(containing)):
            containing[i].reverse()  # innermost first

        candidates = [
            self._has_text(p) and not self._leaves_style_numbering(p, s)
            for p, s in zip(self._paragraphs, styles, strict=True)
        ]
        assigned: dict[int, _Toc] = {}
        for index, style_id in enumerate(styles):
            if not candidates[index]:
                continue
            for toc in containing[index]:
                if style_id in toc.levels:
                    assigned[index] = toc
                    break
        for toc in tocs:  # outer first: an enclosing TOC has its base already
            # The scope may start on its own section title: include its first paragraph.
            for index in range(toc.first, -1, -1):
                owner = assigned.get(index)
                if owner is not None and owner.encloses(toc):
                    toc.base = owner.base + owner.levels[styles[index] or ""]
                    break

        levels: dict[int, int] = {}
        bodies: set[int] = set()
        anchors: dict[int, int] = {}  # TOC id -> level of its last heading so far
        for index, style_id in enumerate(styles):
            owner = assigned.get(index)
            if owner is not None:
                level = owner.base + owner.levels[style_id or ""]
                levels[index] = level
                anchors[id(owner)] = level
                continue
            around = containing[index]
            if not candidates[index]:
                if around and self._styles.is_heading_for_docling(style_id):
                    bodies.add(index)
                continue
            listed_around = {s for t in around for s in t.levels}
            others = [
                t
                for t in tocs
                if style_id in t.levels and t not in around and not listed_around & set(t.levels)
            ]
            if others:
                anchor = next((anchors[id(t)] for t in around if id(t) in anchors), None)
                if anchor is None:
                    anchor = around[0].base if around else 0
                levels[index] = anchor + min(t.levels[style_id or ""] for t in others)
            elif around and self._styles.is_heading_for_docling(style_id):
                bodies.add(index)
        return {i: max(1, min(MAX_LEVEL, lv)) for i, lv in levels.items()}, bodies

    def _leaves_style_numbering(self, paragraph: ET.Element, style_id: str | None) -> bool:
        """A paragraph that switches off its style's numbering, or uses another list:
        templates give heading styles to list items, a real heading keeps the scheme."""
        style_num, _ = self._styles.numbering(style_id)
        direct = _val(paragraph.find(f"{W}pPr/{W}numPr"), "numId")
        if style_num is None or direct is None or direct == style_num:
            return False
        scheme = self._numbering.resolve(style_num, self._styles)
        return direct == "0" or self._numbering.resolve(direct, self._styles) != scheme

    def _docling_headings(self, styles: list[str | None], bodies: set[int]) -> set[int]:
        """Paragraphs docling takes for headings on its own (no TOC decided them)."""
        return {
            i
            for i, style_id in enumerate(styles)
            if i not in bodies and self._styles.is_heading_for_docling(style_id)
        }

    def _make_heading(self, paragraph: ET.Element, level: int) -> None:
        properties = self._properties(paragraph)
        self._set_style(properties, HEADING_STYLE_ID.format(level=level))
        self._set_child(properties, "outlineLvl", str(level - 1))

    def _make_body(self, paragraph: ET.Element) -> None:
        properties = self._properties(paragraph)
        self._set_style(properties, BODY_STYLE_ID)
        self._set_child(properties, "outlineLvl", _BODY_OUTLINE)

    # -------------------------------------------------- rule 2: numbering

    def _write_numbering(
        self, styles: list[str | None], levels: dict[int, int], bodies: set[int]
    ) -> None:
        """Style numbering, and the numbering of headings, become text (rule 2)."""
        for index, paragraph in enumerate(self._paragraphs):
            properties = paragraph.find(f"{W}pPr")
            direct = properties.find(f"{W}numPr") if properties is not None else None
            style_num, style_ilvl = self._styles.numbering(styles[index])
            direct_num = _val(direct, "numId") if direct is not None else None
            num_id = direct_num if direct_num is not None else style_num
            if num_id is None or num_id == "0":
                continue
            ilvl = _int(_val(direct, "ilvl")) if direct is not None else None
            if ilvl is None:
                ilvl = style_ilvl
            if ilvl is None:
                ilvl = self._numbering.level_of_style(num_id, styles[index], self._styles)
            marker = self._numbering.advance(num_id, ilvl or 0, self._styles)
            through_style = direct_num is None
            is_heading = index in levels or (
                index not in bodies and self._styles.is_heading_for_docling(styles[index])
            )
            if marker is None or not (through_style or is_heading):
                continue
            self._prepend_text(paragraph, marker)
            self._switch_numbering_off(paragraph)

    def _prepend_text(self, paragraph: ET.Element, marker: str) -> None:
        if not marker or not self._has_text(paragraph):
            return
        run = ET.Element(f"{W}r")
        text = ET.SubElement(run, f"{W}t")
        text.set(XML_SPACE, "preserve")
        text.text = f"{marker} "
        position = 1 if paragraph.find(f"{W}pPr") is not None else 0
        paragraph.insert(position, run)
        self._parents[run] = paragraph

    def _switch_numbering_off(self, paragraph: ET.Element) -> None:
        properties = self._properties(paragraph)
        num_pr = properties.find(f"{W}numPr")
        if num_pr is None:
            num_pr = ET.Element(f"{W}numPr")
            style = properties.find(f"{W}pStyle")
            properties.insert(1 if style is not None else 0, num_pr)
        self._set_child(num_pr, "numId", "0")

    # -------------------------------------------------- rule 3: layout tables

    def _unwrap_layout_tables(self, headings: set[int]) -> None:
        heading_paragraphs = {self._paragraphs[i] for i in headings}
        for table in reversed(list(self._body.iter(f"{W}tbl"))):  # nested tables first
            if not self._is_plain(table) or self._has_borders(table):
                continue
            if not any(p in heading_paragraphs for p in table.iter(f"{W}p")):
                continue
            parent = self._parents[table]
            position = list(parent).index(table)
            content = [
                child
                for row in table.findall(f"{W}tr")
                for cell in row.findall(f"{W}tc")
                for child in cell
                if child.tag != f"{W}tcPr"
            ]
            parent.remove(table)
            for offset, child in enumerate(content):
                parent.insert(position + offset, child)
                self._parents[child] = parent

    @staticmethod
    def _is_plain(table: ET.Element) -> bool:
        """Rows and cells only, so unwrapping loses nothing (no content controls)."""
        row_tags = {f"{W}tblPr", f"{W}tblGrid", f"{W}tr"}
        cell_tags = {f"{W}trPr", f"{W}tblPrEx", f"{W}tc"}
        return all(child.tag in row_tags for child in table) and all(
            child.tag in cell_tags for row in table.findall(f"{W}tr") for child in row
        )

    def _has_borders(self, table: ET.Element) -> bool:
        properties = table.find(f"{W}tblPr")
        borders = self._styles.table_borders(_val(properties, "tblStyle"))
        borders.update(
            _borders(properties.find(f"{W}tblBorders") if properties is not None else None)
        )
        sides = list(borders.values())
        for row in table.findall(f"{W}tr"):
            exceptions = row.find(f"{W}tblPrEx/{W}tblBorders")
            sides += _borders(exceptions).values()
            for cell in row.findall(f"{W}tc"):
                sides += _borders(cell.find(f"{W}tcPr/{W}tcBorders")).values()
        return any(side not in _NO_BORDER for side in sides)

    # -------------------------------------------------- helpers

    def _properties(self, paragraph: ET.Element) -> ET.Element:
        properties = paragraph.find(f"{W}pPr")
        if properties is None:
            properties = ET.Element(f"{W}pPr")
            paragraph.insert(0, properties)
            self._parents[properties] = paragraph
        return properties

    @staticmethod
    def _set_style(properties: ET.Element, style_id: str) -> None:
        style = properties.find(f"{W}pStyle")
        if style is None:
            style = ET.Element(f"{W}pStyle")
            properties.insert(0, style)
        style.set(f"{W}val", style_id)

    @staticmethod
    def _set_child(parent: ET.Element, tag: str, value: str) -> None:
        child = parent.find(f"{W}{tag}")
        if child is None:
            child = ET.SubElement(parent, f"{W}{tag}")
        child.set(f"{W}val", value)
