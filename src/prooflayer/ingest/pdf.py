"""PDF to `Document`: blocks in reading order, headings, tables with cells, OCR when needed.

What happens to one page, in order:

1. Tables are looked for first (`find_tables`). Each becomes a `Table` with cells that keep
   their box, plus ONE block of page text that holds the table written out.
2. The text blocks of the page are read. A block that lies inside a table is dropped, because
   its words are already in the table block. Counting a number twice would be worse than odd
   formatting.
3. A page with a picture on it and no text at all is rendered to an image and handed to the
   OCR engine (if one was given). Its lines are grouped into blocks marked `source = ocr`.
4. The blocks are put in reading order (`layout.reading_order`) and `page_from_blocks` works
   out the page text and every character offset.

Every block has a page number and a box. Every table cell has a box. That is what lets a
viewer draw a rectangle around the place an answer came from.

What this parser gets wrong on real papers is written down in
`docs/prooflayer/INGEST-LIMITS.md`. It is a list worth reading before trusting the output.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import pymupdf

from prooflayer.ids import document_id_for, sha256_hex, stable_id
from prooflayer.ingest.layout import (
    RawBlock,
    body_font_size,
    group_lines,
    heading_level,
    is_two_column,
    join_lines,
    reading_order,
    split_columns,
    split_side_by_side,
    words_of,
)
from prooflayer.ingest.tables import (
    build_table,
    clean_cell,
    drop_empty_rows_and_columns,
    split_stacked_rows,
    table_text,
)
from prooflayer.interfaces import OcrEngine
from prooflayer.models import (
    BlockDraft,
    BlockKind,
    BoundingBox,
    Document,
    Page,
    Table,
    TextSource,
    page_from_blocks,
)

# Text flags for PyMuPDF. Deliberately WITHOUT "preserve ligatures": the single character "ﬁ"
# is then returned as the two letters "fi", so a search for "first" finds "ﬁrst".
TEXT_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
# The resolution a page is drawn at for OCR. 200 dots per inch keeps 10-point print readable
# and a US letter page at 1700 x 2200 pixels.
OCR_DPI = 200
POINTS_PER_INCH = 72
# Until the whole document is read, a block's printed lines are kept apart by this mark.
# They are joined at the end, when it is known which words the document spells
# (`layout.join_lines` explains why that matters for a hyphen at the end of a line).
LINE_BREAK = "\n"
# A caption belongs to a table when it starts with "Table 3" and sits this close (points).
CAPTION_MAX_GAP = 60.0
_CAPTION = re.compile(r"^(table|tab\.)\s*[0-9ivxlc]+\b", re.IGNORECASE)
_BOLD_FONT = re.compile(r"bold|black|heavy|demi|cmbx|medi", re.IGNORECASE)


@dataclass
class _RawTable:
    rows: list[list[str]]
    boxes: list[list[BoundingBox | None]]
    bbox: BoundingBox
    header_rows: int
    caption: str | None = None


@dataclass
class _RawPage:
    """What was read from one page before the whole document's body font size is known."""

    number: int
    width: float
    height: float
    blocks: list[RawBlock] = field(default_factory=list)
    kinds: dict[int, BlockKind] = field(default_factory=dict)  # ref -> kind
    confidences: dict[int, float] = field(default_factory=dict)  # ref -> OCR confidence
    tables: dict[int, _RawTable] = field(default_factory=dict)  # ref of its block -> table
    ocr: bool = False
    unread: bool = False  # has a picture, has no text, and nothing could read it


def _box(values: Any) -> BoundingBox:
    x0, y0, x1, y1 = (float(v) for v in values)
    # A few PDFs give boxes with the corners swapped; order them so the model accepts them.
    return BoundingBox(x0=min(x0, x1), y0=min(y0, y1), x1=max(x0, x1), y1=max(y0, y1))


def _is_bold(span: dict) -> bool:
    return bool(span["flags"] & pymupdf.TEXT_FONT_BOLD) or bool(_BOLD_FONT.search(span["font"]))


def _text_blocks(page: Any) -> tuple[list[tuple[RawBlock, bool]], int]:
    """The text blocks of a page, each with "is it written sideways", and how many of
    PyMuPDF's own blocks had to be cut because they ran across two columns."""
    found, cut = [], 0
    for block in page.get_text("dict", flags=TEXT_FLAGS)["blocks"]:
        if block["type"] != 0:  # 1 is an image
            continue
        # One record per printed line; `ref` is the line's place in the three lists below.
        lines, spans_of, sideways_of = [], [], []
        for line in block["lines"]:
            text = "".join(span["text"] for span in line["spans"])
            if not text.strip():
                continue
            x0, y0, x1, y1 = line["bbox"]
            lines.append(RawBlock(text=text, x0=x0, y0=y0, x1=x1, y1=y1, ref=len(lines)))
            spans_of.append(line["spans"])
            # `dir` is the direction of writing: (1, 0) is ordinary left-to-right text.
            sideways_of.append(abs(line["dir"][0]) < 0.9)
        # PyMuPDF sometimes hands back ONE block holding a line of the left column and a line
        # of the right column. Cut such a block before anything else looks at it.
        pieces = split_side_by_side(lines, page.rect.width)
        cut += len(pieces) > 1
        for piece in pieces:
            sizes: Counter[float] = Counter()
            all_bold = True
            for line in piece:
                for span in spans_of[line.ref]:
                    letters = len(span["text"].strip())
                    if letters:
                        sizes[round(span["size"], 1)] += letters
                        all_bold = all_bold and _is_bold(span)
            raw = RawBlock(
                text=LINE_BREAK.join(line.text for line in piece),
                x0=min(line.x0 for line in piece),
                y0=min(line.y0 for line in piece),
                x1=max(line.x1 for line in piece),
                y1=max(line.y1 for line in piece),
                font_size=max(sizes, key=lambda size: sizes[size]),
                bold=all_bold,
                n_lines=len(piece),
            )
            found.append((raw, any(sideways_of[line.ref] for line in piece)))
    return found, cut


def _tables(page: Any, counts: Counter) -> tuple[list[_RawTable], int]:
    """The tables on a page, and how many candidates were thrown away."""
    try:
        candidates = page.find_tables().tables
    except Exception:  # the finder is heuristic code; one odd page must not lose the document
        return [], 1
    kept, dropped = [], 0
    for candidate in candidates:
        raw_rows = candidate.extract()
        boxes = [[_box(c) if c else None for c in row.cells] for row in candidate.rows]
        bbox = _box(candidate.bbox)
        # The finder sometimes reports an "external header": a row of column names it believes
        # stands ABOVE the grid. It is NOT used. On the sample papers all four it reported
        # were the last line of the table's caption, cut in the middle of words
        # (docs/prooflayer/INGEST-LIMITS.md).
        if len(boxes) != len(raw_rows) or any(len(r) != len(b) for r, b in zip(raw_rows, boxes)):
            dropped += 1
            continue
        split_rows, boxes = split_stacked_rows(raw_rows, boxes)
        counts["table_rows_split"] += len(split_rows) - len(raw_rows)
        rows = [[clean_cell(text) for text in row] for row in split_rows]
        if any(len(row) != len(rows[0]) for row in rows) or len(boxes) != len(rows):
            dropped += 1
            continue
        rows, boxes = drop_empty_rows_and_columns(rows, boxes)
        # One row or one column is a list or a false alarm, not a table.
        if len(rows) < 2 or len(rows[0]) < 2:
            dropped += 1
            continue
        # header_rows = 1 is the finder's own assumption (the first row names the columns).
        kept.append(_RawTable(rows=rows, boxes=boxes, bbox=bbox, header_rows=1))
    return kept, dropped


def _inside(block: RawBlock, box: BoundingBox) -> bool:
    """Is the middle of the block inside the box?"""
    cx, cy = (block.x0 + block.x1) / 2, (block.y0 + block.y1) / 2
    return box.x0 <= cx <= box.x1 and box.y0 <= cy <= box.y1


def _attach_captions(tables: list[_RawTable], blocks: list[RawBlock]) -> None:
    """Give each table the block that starts like "Table 3" and sits next to it.

    A journal prints its captions either all ABOVE the tables or all BELOW them. So both are
    tried for the whole page and the one that gives more tables a caption wins (on a tie, the
    one with the smaller gaps). Taking simply the nearest caption went wrong on a sample
    paper: with two tables stacked and a caption between them, that caption is the nearest
    one to BOTH tables.
    """
    captions = [block for block in blocks if _CAPTION.match(block.text)]

    def attempt(above: bool) -> tuple[int, float, dict[int, str]]:
        chosen: dict[int, str] = {}
        used: set[int] = set()
        total = 0.0
        for t, table in enumerate(tables):
            best: tuple[float, int] | None = None
            for c, caption in enumerate(captions):
                gap = table.bbox.y0 - caption.y1 if above else caption.y0 - table.bbox.y1
                # -5: a caption may touch or slightly overlap the box the finder reports.
                if (
                    c not in used
                    and -5.0 <= gap <= CAPTION_MAX_GAP
                    and (best is None or gap < best[0])
                ):
                    best = (gap, c)
            if best is not None:
                used.add(best[1])
                chosen[t] = captions[best[1]].text
                total += best[0]
        return len(chosen), -total, chosen

    _count, _gaps, chosen = max(attempt(above=True), attempt(above=False), key=lambda r: r[:2])
    for t, table in enumerate(tables):
        table.caption = chosen.get(t)


class PdfParser:
    """`Parser` for PDF files, on PyMuPDF.

    `ocr`: an `OcrEngine`, or None. Without one, a scanned page comes back empty and the
    document's metadata says so (`partial`, `pages_without_text`): it is never passed off as a
    page that had nothing on it.
    """

    name = "pymupdf/1"
    media_type = "application/pdf"

    def __init__(
        self, ocr: OcrEngine | None = None, *, tables: bool = True, ocr_dpi: int = OCR_DPI
    ) -> None:
        self.ocr = ocr
        self.tables = tables
        self.ocr_dpi = ocr_dpi

    # ------------------------------------------------------------------ one page, raw

    def _read_page(self, page: Any, number: int, counts: Counter) -> _RawPage:
        raw = _RawPage(number=number, width=page.rect.width, height=page.rect.height)
        tables, dropped = _tables(page, counts) if self.tables else ([], 0)
        counts["table_candidates_dropped"] += dropped

        texts, cut = _text_blocks(page)
        counts["blocks_cut_side_by_side"] += cut

        def add(block: RawBlock, kind: BlockKind) -> int:
            ref = len(raw.blocks)
            # dataclasses.replace would do the same; spelled out to keep the fields in view.
            raw.blocks.append(RawBlock(**{**block.__dict__, "ref": ref}))
            raw.kinds[ref] = kind
            return ref

        for block, sideways in texts:
            if any(_inside(block, table.bbox) for table in tables):
                continue  # its words are in the table block
            add(block, BlockKind.other if sideways else BlockKind.text)
        for table in tables:
            b = table.bbox
            ref = add(
                RawBlock(text=table_text(table.rows), x0=b.x0, y0=b.y0, x1=b.x1, y1=b.y1),
                BlockKind.table,
            )
            raw.tables[ref] = table

        if not raw.blocks and (page.get_images() or page.get_drawings()):
            self._read_with_ocr(page, raw, add)
        return raw

    def _read_with_ocr(self, page: Any, raw: _RawPage, add: Any) -> None:
        if self.ocr is None:
            raw.unread = True
            return
        png = page.get_pixmap(dpi=self.ocr_dpi).tobytes("png")
        # The engine answers in pixels of the picture. One pixel is 72/dpi points.
        scale = POINTS_PER_INCH / self.ocr_dpi
        lines, confidence = [], {}
        for index, line in enumerate(self.ocr.read(png)):
            b = line.bbox
            lines.append(
                RawBlock(
                    text=line.text,
                    x0=b.x0 * scale,
                    y0=b.y0 * scale,
                    x1=b.x1 * scale,
                    y1=b.y1 * scale,
                    ref=index,
                )
            )
            confidence[index] = line.confidence
        for group in group_lines(lines):
            ref = add(
                RawBlock(
                    text=LINE_BREAK.join(line.text for line in group),
                    x0=min(line.x0 for line in group),
                    y0=min(line.y0 for line in group),
                    x1=max(line.x1 for line in group),
                    y1=max(line.y1 for line in group),
                    n_lines=len(group),
                ),
                BlockKind.text,
            )
            # The block is only as sure as its least sure line.
            raw.confidences[ref] = min(confidence[line.ref] for line in group)
        raw.ocr = bool(raw.blocks)
        raw.unread = not raw.blocks

    # ------------------------------------------------------------------ the document

    def parse(self, data: bytes, *, source_name: str, collection: str = "default") -> Document:
        try:
            pdf = pymupdf.open(stream=data, filetype="pdf")
        except Exception as error:  # PyMuPDF raises several unrelated types for bad bytes
            raise ValueError(f"{source_name} is not a PDF this parser can read: {error}") from error
        with pdf:
            if pdf.needs_pass:
                raise ValueError(f"{source_name} is password-protected")
            if pdf.page_count == 0:
                raise ValueError(f"{source_name} has no pages")
            counts: Counter = Counter()
            raw_pages = [self._read_page(page, n, counts) for n, page in enumerate(pdf, start=1)]
            pdf_title = " ".join((pdf.metadata or {}).get("title", "").split())

        digest = sha256_hex(data)
        document_id = document_id_for(collection, digest)
        # The body size is taken over the WHOLE document: one page may be all references.
        body = body_font_size([b for raw in raw_pages for b in raw.blocks])
        known_words = words_of(
            line
            for raw in raw_pages
            for b in raw.blocks
            if raw.kinds[b.ref] is not BlockKind.table
            for line in b.text.split(LINE_BREAK)
        )
        pages = [self._build_page(document_id, raw, body, known_words, counts) for raw in raw_pages]

        two_column = [
            raw.number for raw in raw_pages if is_two_column(*split_columns(raw.blocks, raw.width))
        ]
        unread = [raw.number for raw in raw_pages if raw.unread]
        ocr_pages = [raw.number for raw in raw_pages if raw.ocr]
        headings = [b for page in pages for b in page.blocks if b.kind is BlockKind.heading]
        # No title stored in the file: take the first heading of the highest rank on page 1.
        # A title printed on two lines can come back as its first line only.
        on_first = [b for b in headings if b.page_number == 1]
        best = min((b.heading_level or 9 for b in on_first), default=9)
        top = [b for b in on_first if (b.heading_level or 9) == best]
        title = pdf_title or (top[0].text if top else "") or source_name
        return Document(
            document_id=document_id,
            collection=collection,
            title=title,
            source_name=source_name,
            media_type=self.media_type,
            sha256=digest,
            parser=self.name,
            pages=pages,
            metadata={
                "pymupdf_version": pymupdf.__version__,
                "body_font_size": body,
                "tables": sum(len(page.tables) for page in pages),
                "table_candidates_dropped": counts["table_candidates_dropped"],
                "blocks_cut_side_by_side": counts["blocks_cut_side_by_side"],
                "table_rows_split": counts["table_rows_split"],
                "line_end_hyphens_removed": counts["line_end_hyphens_removed"],
                "line_end_hyphens_kept": counts["line_end_hyphens_kept"],
                "two_column_pages": ",".join(map(str, two_column)),
                "pages_ocr": ",".join(map(str, ocr_pages)),
                "ocr_engine": self.ocr.name if (self.ocr is not None and ocr_pages) else "",
                # A page with a picture and no text that nobody could read. `partial` is the
                # promise of the Parser interface: a document with holes says it has holes.
                "pages_without_text": ",".join(map(str, unread)),
                "partial": bool(unread),
            },
        )

    def _build_page(
        self, document_id: str, raw: _RawPage, body: float, known_words: set[str], counts: Counter
    ) -> Page:
        # Now the printed lines of each block become one line of text.
        text_of: dict[int, str] = {}
        for block in raw.blocks:
            if raw.kinds[block.ref] is BlockKind.table:
                text_of[block.ref] = block.text
                continue
            lines = block.text.split(LINE_BREAK)
            text_of[block.ref] = join_lines(lines, known_words)
            # Joining with no known words keeps every hyphen, so the difference in length is
            # the number of hyphens that were removed.
            removed = len(join_lines(lines)) - len(text_of[block.ref])
            at_line_end = sum(
                1
                for upper, lower in zip(lines, lines[1:], strict=False)
                if upper.rstrip().endswith("-") and lower.lstrip()[:1].islower()
            )
            counts["line_end_hyphens_removed"] += removed
            counts["line_end_hyphens_kept"] += at_line_end - removed
        _attach_captions(
            list(raw.tables.values()),
            [
                RawBlock(**{**block.__dict__, "text": text_of[block.ref]})
                for block in raw.blocks
                if raw.kinds[block.ref] is BlockKind.text
            ],
        )
        ordered = reading_order(raw.blocks, raw.width)
        drafts, table_ids = [], {}
        for block in ordered:
            kind = raw.kinds[block.ref]
            level = None
            table_id = None
            if kind is BlockKind.table:
                # Numbered in reading order, so the same file always gives the same ids.
                table_id = stable_id("tbl", document_id, raw.number, len(table_ids))
                table_ids[block.ref] = table_id
            elif kind is BlockKind.text and not raw.ocr:
                level = heading_level(block, body)
                if level is not None:
                    kind = BlockKind.heading
            drafts.append(
                BlockDraft(
                    text=text_of[block.ref],
                    kind=kind,
                    bbox=BoundingBox(x0=block.x0, y0=block.y0, x1=block.x1, y1=block.y1),
                    source=TextSource.ocr if raw.ocr else TextSource.native,
                    confidence=raw.confidences.get(block.ref),
                    heading_level=level,
                    table_id=table_id,
                )
            )
        page = page_from_blocks(document_id, raw.number, drafts, width=raw.width, height=raw.height)
        if not table_ids:
            return page
        # The block ids exist only now. Read them back instead of computing them a second
        # time here: one formula in one place (`page_from_blocks`).
        block_of = {b.table_id: b.block_id for b in page.blocks if b.table_id}
        tables: list[Table] = []
        for ref, table_id in table_ids.items():
            table = raw.tables[ref]
            tables.append(
                build_table(
                    table_id=table_id,
                    page_number=raw.number,
                    rows=table.rows,
                    boxes=table.boxes,
                    header_rows=table.header_rows,
                    bbox=table.bbox,
                    caption=table.caption,
                    block_id=block_of[table_id],
                )
            )
        return page.model_copy(update={"tables": tables})
