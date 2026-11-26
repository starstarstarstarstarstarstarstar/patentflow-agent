"""Patent XML to `Document`, so that patent text enters the engine like any other document.

Two shapes of XML are read, both published by the US patent office: the older "Red Book"
files (`<us-patent-application>`, tags such as `<claim-text>`) and WIPO standard ST.96
(`<pat:ClaimText>`, with namespaces). They use different spellings for the same things, so
tags are compared by their LOCAL name, lower-cased, hyphens removed: `claim-text` and
`pat:ClaimText` both become `claimtext`.

XML has no pages and no layout: the document is ONE page, and blocks have no box. What a
block does keep is `section` (`title`, `abstract`, `description`, `claims`), which is how
patent text is cited.

This file does not import PatentFlow (CONTRACT rule 4). PatentFlow has its own XML reader for
its own data model; this one fills the engine's model.
"""

from __future__ import annotations

import html.entities
import re
import xml.etree.ElementTree as ET

from prooflayer.ids import document_id_for, sha256_hex, stable_id
from prooflayer.ingest.tables import (
    build_table,
    clean_cell,
    drop_empty_rows_and_columns,
    table_text,
)
from prooflayer.models import BlockDraft, BlockKind, Document, Table, page_from_blocks

_XML_OWN = {"amp", "lt", "gt", "quot", "apos"}
_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
UNKNOWN_CHARACTER = "�"  # the standard "a character was here and could not be read" mark
_ROW_TAGS = {"row", "tr", "tablerow"}
_CELL_TAGS = {"entry", "td", "th", "tablecell"}


def local(tag: object) -> str:
    """`{namespace}ClaimText` and `claim-text` both become `claimtext`."""
    return str(tag).rsplit("}", 1)[-1].replace("-", "").lower() if isinstance(tag, str) else ""


def split_patent_xml(data: bytes) -> list[bytes]:
    """Cut a file of many documents glued end to end (the weekly bulk files) into single ones."""
    starts = [m.start() for m in re.finditer(rb"<\?xml", data)]
    if len(starts) <= 1:
        return [data]
    return [data[a:b] for a, b in zip(starts, [*starts[1:], len(data)], strict=True)]


def _named_entities(text: str) -> tuple[str, int]:
    """Replace names such as `&deg;` by the character itself. Returns (text, how many unknown).

    Why this is needed: the names are declared in a separate file (the DTD) that is not read,
    and without it the XML reader stops at the first `&deg;`. A name nobody knows becomes the
    visible mark U+FFFD instead of vanishing, and is counted.
    """
    unknown = 0

    def swap(match: re.Match[str]) -> str:
        nonlocal unknown
        name = match.group(1)
        if name in _XML_OWN:
            return match.group(0)
        character = html.entities.html5.get(name + ";")
        if character is None:
            unknown += 1
            return UNKNOWN_CHARACTER
        # "&lt;"-like characters must stay escaped or they would be read as markup.
        return character.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    return _ENTITY.sub(swap, text), unknown


def _text(element: ET.Element, skip: frozenset[str] = frozenset()) -> str:
    """All the text inside an element on one line, leaving out the subtrees named in `skip`."""
    parts = [element.text or ""]
    for child in element:
        if local(child.tag) not in skip:
            parts.append(_text(child, skip))
        parts.append(child.tail or "")
    return clean_cell("".join(parts))


def _first(root: ET.Element, name: str) -> ET.Element | None:
    return next((e for e in root.iter() if local(e.tag) == name), None)


def _table_rows(table: ET.Element) -> tuple[list[list[str]], int]:
    """The rows of an XML table and how many of them stand in its header part."""
    in_header = {
        id(row)
        for head in table.iter()
        if local(head.tag) == "thead"
        for row in head.iter()
        if local(row.tag) in _ROW_TAGS
    }
    rows, header_rows = [], 0
    for row in table.iter():
        if local(row.tag) not in _ROW_TAGS:
            continue
        cells = [_text(cell) for cell in row if local(cell.tag) in _CELL_TAGS]
        if not any(cells):
            continue
        rows.append(cells)
        header_rows += id(row) in in_header
    if not rows:
        return [], 0
    # A cell that spans two columns is written once in the XML, so rows can be short. Pad
    # them on the right: the text is kept, the column of a value after a span may be off.
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    rows, _ = drop_empty_rows_and_columns(rows, [[None] * width for _ in rows])
    return rows, min(header_rows, len(rows))


class PatentXmlParser:
    """`Parser` for ONE patent document in Red Book or ST.96 XML."""

    name = "patent-xml/1"
    media_type = "application/xml"

    def parse(self, data: bytes, *, source_name: str, collection: str = "default") -> Document:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError(f"{source_name} is not UTF-8 XML") from error
        if len(re.findall(r"<\?xml", text)) > 1:
            raise ValueError(
                f"{source_name} holds more than one XML document; cut it with split_patent_xml()"
            )
        if "<!ENTITY" in text:
            # A file that defines its own entities can make the reader build gigabytes of text
            # out of a few lines. Patent XML never needs it, so it is refused outright.
            raise ValueError(f"{source_name} declares its own XML entities; refused")
        text, unknown_entities = _named_entities(text)
        try:
            root = ET.fromstring(text)
        except ET.ParseError as error:
            raise ValueError(f"{source_name} is not well-formed XML: {error}") from error

        digest = sha256_hex(data)
        document_id = document_id_for(collection, digest)
        drafts: list[BlockDraft] = []
        tables: list[tuple[str, list[list[str]], int]] = []  # table id, rows, header rows

        def add_table(element: ET.Element, section: str) -> None:
            rows, header_rows = _table_rows(element)
            if not rows:
                return
            table_id = stable_id("tbl", document_id, 1, len(tables))
            tables.append((table_id, rows, header_rows))
            drafts.append(
                BlockDraft(
                    text=table_text(rows), kind=BlockKind.table, section=section, table_id=table_id
                )
            )

        def walk(element: ET.Element, section: str) -> None:
            name = local(element.tag)
            if name == "heading":
                words = _text(element)
                if words:
                    drafts.append(
                        BlockDraft(
                            text=words, kind=BlockKind.heading, heading_level=2, section=section
                        )
                    )
            elif name == "table":
                add_table(element, section)
            elif name == "p":
                words = _text(element, skip=frozenset({"table"}))
                if words:
                    drafts.append(BlockDraft(text=words, section=section))
                for inner in element.iter():
                    if local(inner.tag) == "table":
                        add_table(inner, section)
            else:
                for child in element:
                    walk(child, section)

        title_element = _first(root, "inventiontitle")
        title = _text(title_element) if title_element is not None else ""
        if title:
            drafts.append(
                BlockDraft(text=title, kind=BlockKind.heading, heading_level=1, section="title")
            )
        for section in ("abstract", "description"):
            part = _first(root, section)
            if part is not None:
                walk(part, section)
        claims = _first(root, "claims")
        for claim in claims.iter() if claims is not None else ():
            if local(claim.tag) == "claim":
                words = _text(claim)
                if words:
                    drafts.append(BlockDraft(text=words, section="claims"))
        if not drafts:
            raise ValueError(f"{source_name}: no title, abstract, description or claims found")

        page = page_from_blocks(document_id, 1, drafts)
        if tables:
            block_of = {b.table_id: b.block_id for b in page.blocks if b.table_id}
            built: list[Table] = [
                build_table(
                    table_id=table_id,
                    page_number=1,
                    rows=rows,
                    header_rows=header_rows,
                    block_id=block_of[table_id],
                )
                for table_id, rows, header_rows in tables
            ]
            page = page.model_copy(update={"tables": built})
        return Document(
            document_id=document_id,
            collection=collection,
            title=title or source_name,
            source_name=source_name,
            media_type=self.media_type,
            sha256=digest,
            parser=self.name,
            pages=[page],
            metadata={
                "xml_root": local(root.tag),
                "publication_number": _publication_number(root),
                "unknown_entities": unknown_entities,
            },
        )


def _publication_number(root: ET.Element) -> str:
    """Country, number and kind of the PUBLICATION (a public number), or "" when not found."""
    home = _first(root, "publicationreference")  # Red Book
    if home is None:
        home = _first(root, "publicationidentification")  # ST.96
    if home is None:
        return ""

    def value(*names: str) -> str:
        for name in names:
            element = _first(home, name)
            if element is not None and (element.text or "").strip():
                return (element.text or "").strip()
        return ""

    number = value("docnumber", "publicationnumber")
    if not number:
        return ""
    return value("country", "ipofficecode") + number + value("kind", "patentdocumentkindcode")
