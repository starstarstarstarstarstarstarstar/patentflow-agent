"""Ingest: PDF, plain text and patent XML into the engine's `Document`.

The PDFs are made inside the tests (`tests/prooflayer_pdfs.py`), so each expected number below
can be checked against the line that put the text on the page. Where a value is worked out by
hand the arithmetic is written beside it.
"""

import struct
from pathlib import Path

import pytest
from prooflayer_fakes import BlockChunker
from prooflayer_pdfs import (
    CAPTION,
    FOOTER,
    INTRO,
    LEFT_1,
    LEFT_2,
    LONG_BOLD,
    PARAGRAPH,
    RIGHT_1,
    RIGHT_2,
    TABLE_ROWS,
    TITLE,
    blank_pdf,
    hyphen_pdf,
    locked_pdf,
    scanned_pdf,
    table_pdf,
    text_pdf,
    two_column_pdf,
)

from prooflayer.ingest import (
    PatentXmlParser,
    PdfParser,
    PlainTextParser,
    RapidOcrEngine,
    cell_offsets,
    cell_span,
    ocr_unavailable_reason,
    parse_bytes,
    parser_for,
    split_patent_xml,
    table_text,
)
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
)
from prooflayer.ingest.tables import drop_empty_rows_and_columns, split_stacked_rows
from prooflayer.interfaces import OcrEngine, Parser
from prooflayer.models import BlockKind, BoundingBox, OcrLine, TextSource, chunk_problems

DATA = Path(__file__).parent / "data"


def block(text, x0, y0, x1, y1, **more):
    return RawBlock(text=text, x0=x0, y0=y0, x1=x1, y1=y1, **more)


# ------------------------------------------------------------------ layout rules, by hand


def test_one_column_reads_top_to_bottom_and_a_shared_line_left_to_right():
    a = block("a", 72, 100, 200, 112)
    b = block("b", 300, 101, 400, 113)  # 1 point lower than a: the same line
    c = block("c", 72, 120, 200, 132)
    assert [x.text for x in reading_order([c, b, a], page_width=612)] == ["a", "b", "c"]


def test_two_columns_are_read_left_column_first_inside_each_band():
    # Page 612 wide: the middle is 306, the margin 5% = 30.6. "wide" crosses 275.4 .. 336.6.
    left_1 = block("L1", 72, 100, 290, 200)
    right_1 = block("R1", 320, 98, 540, 200)  # starts HIGHER than L1
    wide = block("W", 72, 300, 540, 320)
    left_2 = block("L2", 72, 400, 290, 500)
    right_2 = block("R2", 320, 400, 540, 500)
    shuffled = [right_2, wide, left_2, right_1, left_1]
    assert [b.text for b in reading_order(shuffled, 612)] == ["L1", "R1", "W", "L2", "R2"]


def test_two_columns_of_one_block_each_are_still_two_columns():
    # A page of references as PyMuPDF returned it for a sample paper: each column is ONE
    # block. Here the right one starts higher, so "top to bottom" alone would read it first.
    left = block("A" * 500, 54, 60, 293, 704)
    right = block("S" * 500, 320, 50, 558, 704)
    assert is_two_column(*split_columns([right, left], 612)) is True
    assert reading_order([right, left], 612) == [left, right]


def test_a_date_on_the_right_does_not_make_a_page_two_column():
    # Left side runs from 100 to 600. Right side: two short things at the very top, 50 to 70.
    # They share no height (min(600, 70) - max(100, 50) = -30), so this is one column.
    blocks = [
        block("para 1", 72, 100, 290, 300),
        block("para 2", 72, 320, 290, 600),
        block("date", 400, 50, 540, 60),
        block("page 3", 500, 62, 540, 70),
    ]
    left, right, wide = split_columns(blocks, 612)
    assert (len(left), len(right), len(wide)) == (2, 2, 0)
    assert is_two_column(left, right) is False
    assert [b.text for b in reading_order(blocks, 612)] == ["date", "page 3", "para 1", "para 2"]


def test_body_size_is_the_size_most_characters_have():
    blocks = [
        block("x" * 1000, 0, 0, 1, 1, font_size=10.0),
        block("Big title", 0, 0, 1, 1, font_size=18.0),
        block("y" * 200, 0, 0, 1, 1, font_size=8.0),
    ]
    assert body_font_size(blocks) == 10.0
    assert body_font_size([block("ocr line", 0, 0, 1, 1)]) == 0.0  # no size known


@pytest.mark.parametrize(
    ("size", "bold", "text", "lines", "expected"),
    [
        (18.0, False, "Sintering", 1, 1),  # 18 / 10 = 1.8, at least 1.5
        (12.0, False, "2.1 Powder", 1, 2),  # 1.2, at least 1.15
        (10.0, True, "Results", 1, 3),  # body size, all bold
        (10.0, False, "Results", 1, None),  # body size, not bold: an ordinary line
        (18.0, False, "42", 1, None),  # no letter: a big page number
        (18.0, False, "tM", 1, None),  # a label inside a figure: no word of 3 letters
        (18.0, False, "P(x,t|0)", 1, None),  # a formula: letters, but no word
        (9.0, True, "II. METHODS", 1, 3),  # 9 point bold over 10 point: 0.9, at least 0.85
        (8.0, True, "tiny bold label", 1, None),  # 0.8: too small to be a heading
        (10.0, True, "b" * 151, 1, None),  # too long to be a heading
        (12.0, False, "four lines", 4, None),  # too many lines
    ],
)
def test_heading_level_by_size_then_by_bold(size, bold, text, lines, expected):
    candidate = block(text, 0, 0, 1, 1, font_size=size, bold=bold, n_lines=lines)
    assert heading_level(candidate, body_size=10.0) == expected


def test_ocr_lines_of_two_columns_are_not_glued_across_the_gap():
    # Line height 18. Inside a column the next line starts 2 below the last (2 <= 0.7 * 18).
    lines = [
        block("left a", 72, 100, 280, 118),
        block("right a", 320, 100, 540, 118),
        block("left b", 72, 120, 280, 138),
        block("right b", 320, 120, 540, 138),
        block("left far below", 72, 300, 280, 318),  # 162 below: a new paragraph
    ]
    groups = [[line.text for line in group] for group in group_lines(lines)]
    assert groups == [["left a", "left b"], ["right a", "right b"], ["left far below"]]


def test_a_block_that_runs_across_two_columns_is_cut_in_two():
    # What PyMuPDF really returned for the two-column test page: ONE block whose first line
    # is in the right column (x 320..518) and whose second line is in the left (x 72..276).
    # The page is 612 wide, so its middle is 306: one line ends before it, one starts after
    # it, and they are 320 - 276 = 44 points apart.
    right = block("Right one.", 320, 118, 518, 132)
    left = block("Left one.", 72, 120, 276, 134)
    assert split_side_by_side([right, left], 612) == [[left], [right]]


def test_a_gap_that_is_not_at_the_middle_of_the_page_cuts_nothing():
    # A heading as a physics journal prints it: the number, a gap of 13 points, the words.
    # The words cross the middle (306), so this is one heading, not two columns.
    heading = [block("II.", 165, 526, 182, 535), block("COMPUTATIONAL METHODS", 195, 526, 508, 535)]
    assert split_side_by_side(heading, 612) == [heading]
    # A formula in the middle of the page with its number at the right edge: the formula
    # crosses the middle, so the number stays with it.
    formula = [block("dx/dt = n(t)", 280, 200, 335, 215), block("(1)", 548, 203, 562, 213)]
    assert split_side_by_side(formula, 612) == [formula]
    # The stacked lines of an ordinary paragraph in the left column.
    stacked = [block("a full line", 72, 100, 290, 112), block("end.", 72, 114, 100, 126)]
    assert split_side_by_side(stacked, 612) == [stacked]


def test_formula_numbers_at_the_right_edge_do_not_make_a_page_two_column():
    # One column of text 468 points wide, two short formulas left of the middle, and their
    # numbers at the right edge. Tests 1 and 2 of is_two_column pass (two blocks each side,
    # same heights). Test 3 stops it: the wide paragraphs hold 600 of the 628 characters.
    blocks = [
        block("p" * 300, 72, 100, 540, 180),
        block("x = a + b", 150, 200, 250, 215),
        block("(1)", 520, 200, 540, 215),
        block("q" * 300, 72, 240, 540, 320),
        block("y = c - d", 150, 340, 250, 355),
        block("(2)", 520, 340, 540, 355),
    ]
    left, right, wide = split_columns(blocks, 612)
    assert (len(left), len(right), len(wide)) == (2, 2, 2)
    assert is_two_column(left, right) is True  # without the wide blocks it is fooled
    assert is_two_column(left, right, wide) is False


def test_lines_join_with_a_space_and_a_line_end_hyphen_is_kept():
    assert join_lines(["was sintered", "at  1070 C"]) == "was sintered at 1070 C"
    assert join_lines(["a high-", "entropy alloy"]) == "a high-entropy alloy"
    assert join_lines(["sinter-", "ing"]) == "sinter-ing"  # kept, not guessed away
    assert join_lines(["between 5 -", "10 percent"]) == "between 5 - 10 percent"


def test_a_line_end_hyphen_goes_only_when_the_document_spells_the_word_without_it():
    known = {"efficient", "the", "alloy"}
    assert join_lines(["is effi-", "cient"], known) == "is efficient"
    # "highentropy" is not a word the document spells: the hyphen stays.
    assert join_lines(["a high-", "entropy alloy"], known) == "a high-entropy alloy"
    # A capital letter after the hyphen is never joined: "X-" + "Ray" may be two things.
    assert join_lines(["the X-", "Ray source"], {"xray"}) == "the X- Ray source"


# ------------------------------------------------------------------ tables, by hand


def test_cell_offsets_are_counted_not_searched():
    rows = [["Sample", "Temp (C)"], ["A", "1070"], ["B", "1070"]]
    text = table_text(rows)
    assert text == "Sample | Temp (C)\nA | 1070\nB | 1070"
    offsets = cell_offsets(rows)
    # Row 0 is 6 + 3 + 8 = 17 characters, then a line break: row 1 starts at 18.
    # "A", then " | " (3): "1070" starts at 18 + 1 + 3 = 22 and ends at 26.
    assert offsets[(1, 1)] == (22, 26)
    # Row 2 starts at 26 + 1 = 27; its "1070" is the SAME text at 27 + 4 = 31.
    assert offsets[(2, 1)] == (31, 35)
    assert all(text[a:b] == rows[r][c] for (r, c), (a, b) in offsets.items())


def test_a_column_with_no_text_is_dropped_with_its_boxes():
    box = BoundingBox(x0=0, y0=0, x1=1, y1=1)
    rows = [["a", "", "b"], ["", "", ""], ["c", "", "d"]]
    boxes = [[box, None, box], [None, None, None], [box, None, box]]
    kept_rows, kept_boxes = drop_empty_rows_and_columns(rows, boxes)
    assert kept_rows == [["a", "b"], ["c", "d"]]
    assert kept_boxes == [[box, box], [box, box]]


def test_rows_the_finder_merged_are_cut_apart_when_every_cell_has_the_same_lines():
    def box(y0, y1):
        return BoundingBox(x0=0, y0=y0, x1=50, y1=y1)

    rows = [["Model", "HOMO"], ["UM\nNC\nOurs", "0.0076\n0.0074\n0.0063"]]
    boxes = [[box(0, 10), box(0, 10)], [box(10, 40), box(10, 40)]]
    new_rows, new_boxes = split_stacked_rows(rows, boxes)
    assert new_rows == [["Model", "HOMO"], ["UM", "0.0076"], ["NC", "0.0074"], ["Ours", "0.0063"]]
    # The merged cell ran from y = 10 to y = 40: three equal slices of 10.
    assert [(b[0].y0, b[0].y1) for b in new_boxes] == [(0, 10), (10, 20), (20, 30), (30, 40)]


def test_rows_with_unequal_line_counts_are_left_alone():
    # "CaSnS" with its subscript 3 is two lines for the finder, the number beside it is one.
    # Nothing says which line belongs to which row, so the row is not touched.
    rows = [["CaSnS\n3\nSrSnS\n3", "0.77\n0.83"]]
    boxes = [[None, None]]
    assert split_stacked_rows(rows, boxes) == (
        [["CaSnS\n3\nSrSnS\n3", "0.77\n0.83"]],
        [[None, None]],
    )
    # An empty cell does not count: the row is still cut by its cells that have text.
    assert split_stacked_rows([["a\nb", None, "1\n2"]], [[None, None, None]])[0] == [
        ["a", "", "1"],
        ["b", "", "2"],
    ]


# ------------------------------------------------------------------ PDF with a text layer


def test_text_pdf_gives_blocks_with_page_box_and_exact_offsets():
    document = PdfParser().parse(text_pdf(), source_name="sinter.pdf")
    assert (document.parser, document.media_type) == ("pymupdf/1", "application/pdf")
    assert len(document.pages) == 1
    page = document.pages[0]
    assert (page.width, page.height) == (612, 792)
    assert [b.text for b in page.blocks] == [
        "Sintering",
        PARAGRAPH,  # three printed lines, joined by single spaces: the sentence as written
        "2.1 Powder preparation",
        "Results",
        LONG_BOLD,
    ]
    # The page text is the blocks joined by a blank line, and the offsets are slices of it.
    assert page.text.startswith("Sintering\n\nThe pellet was pressed")
    first, second = page.blocks[0], page.blocks[1]
    assert (first.char_start, first.char_end) == (0, 9)
    assert (second.char_start, second.char_end) == (11, 11 + len(PARAGRAPH))
    for b in page.blocks:
        assert page.text[b.char_start : b.char_end] == b.text
        assert b.page_number == 1 and b.bbox is not None and b.source is TextSource.native

    # "Sintering" was put at x = 72 with its baseline at y = 100, in 18 point type.
    box = first.bbox
    assert box.x0 == pytest.approx(72, abs=0.5)
    assert box.y0 < 100 < box.y1  # the baseline runs through the box
    assert box.y1 - box.y0 < 2 * 18  # and the box is one line high
    # The paragraph box starts at the left edge it was given and stays inside its right edge.
    assert second.bbox.x0 == pytest.approx(72, abs=0.5) and second.bbox.x1 <= 540


def test_headings_are_found_by_size_and_bold_and_long_bold_prose_is_not_one():
    page = PdfParser().parse(text_pdf(), source_name="sinter.pdf").pages[0]
    assert [(b.kind.value, b.heading_level) for b in page.blocks] == [
        ("heading", 1),  # 18 point over a 10 point body: 1.8
        ("text", None),
        ("heading", 2),  # 12 point: 1.2
        ("heading", 3),  # 10 point, bold
        ("text", None),  # bold, but 169 characters long
    ]


def test_title_falls_back_to_the_first_big_heading_and_ids_repeat():
    # Build the file ONCE. Two calls of text_pdf() give two different files: PyMuPDF writes a
    # fresh random file id into each, so their checksums differ though the pages look the same
    # (docs/prooflayer/DEBUGGING-NOTES.md, entry 4).
    data = text_pdf()
    first = PdfParser().parse(data, source_name="sinter.pdf")
    again = PdfParser().parse(data, source_name="sinter.pdf")
    assert first.title == "Sintering"
    assert first.metadata["body_font_size"] == 10.0
    assert first.metadata["partial"] is False
    # Same bytes in, same ids and same offsets out (only the time stamp differs).
    assert first.model_dump(exclude={"created_at"}) == again.model_dump(exclude={"created_at"})


def test_a_word_broken_at_a_line_end_is_mended_from_the_document_itself():
    document = PdfParser().parse(hyphen_pdf(), source_name="hyphen.pdf")
    assert document.pages[0].text == (
        "The process is efficient and the high-entropy alloy is efficient."
    )
    assert document.metadata["line_end_hyphens_removed"] == 1
    assert document.metadata["line_end_hyphens_kept"] == 1


def test_two_columns_come_out_in_reading_order():
    document = PdfParser().parse(two_column_pdf(), source_name="two.pdf")
    page = document.pages[0]
    assert [b.text for b in page.blocks] == [TITLE, LEFT_1, LEFT_2, RIGHT_1, RIGHT_2, FOOTER]
    assert document.metadata["two_column_pages"] == "1"
    # PyMuPDF glued "Right one" and "Left one" into one block; the parser cut it and says so.
    assert document.metadata["blocks_cut_side_by_side"] == 1
    # The trap in the file: the right column starts higher than the left one.
    by_text = {b.text: b for b in page.blocks}
    assert by_text[RIGHT_1].bbox.y0 < by_text[LEFT_1].bbox.y0
    assert page.blocks[0].kind is BlockKind.heading  # 14 point title over a 10 point body


def test_table_becomes_cells_with_boxes_and_one_block_of_text():
    document = PdfParser().parse(table_pdf(), source_name="table.pdf")
    page = document.pages[0]
    assert len(page.tables) == 1
    table = page.tables[0]
    assert (table.n_rows, table.n_cols, table.header_rows) == (3, 2, 1)
    assert table.rows() == TABLE_ROWS
    assert table.caption == CAPTION
    assert table.page_number == 1

    cells = {(c.row, c.col): c for c in table.cells}
    assert all(c.bbox is not None for c in cells.values())
    # The inner ruling lines were drawn at x = 200, y = 420 and y = 440. Cell (1, 0) is "A".
    a = cells[(1, 0)].bbox
    assert (a.x1, a.y0, a.y1) == pytest.approx((200, 420, 440), abs=0.6)
    # "1100" (row 2, column 1) starts at x = 204 with its baseline at y = 454.
    b = cells[(2, 1)].bbox
    assert b.x0 <= 206 <= b.x1 and b.y0 <= 450 <= b.y1

    # The table is also ONE block of page text, tied to the table both ways.
    [table_block] = [x for x in page.blocks if x.kind is BlockKind.table]
    assert table_block.text == "Sample | Temp (C)\nA | 1070\nB | 1100"
    assert (table_block.table_id, table.block_id) == (table.table_id, table_block.block_id)
    assert [x.text for x in page.blocks] == [INTRO, CAPTION, table_block.text]
    # No cell's words are on the page a second time as a loose text block.
    assert page.text.count("1070") == 1

    # A single cell can be cited: row 1, column 1 sits 22 characters into the block
    # ("Sample | Temp (C)" is 17, a line break, "A", " | ").
    span = cell_span(document, table, 1, 1)
    assert span.char_start == table_block.char_start + 22
    assert document.span_text(span) == "1070"
    assert span.bbox == cells[(1, 1)].bbox
    assert cell_span(document, table, 0, 0).page_number == 1


def test_a_caption_between_two_tables_goes_to_the_table_above_it_when_captions_are_below():
    # Seen on a sample paper. Two tables, one above the other, captions printed BELOW:
    #   table A   y 100..200        "Table 2" at y 210..222 (10 under A, 18 over B)
    #   table B   y 240..300        "Table 3" at y 310..322 (10 under B)
    # "The nearest caption" gives "Table 2" to both A and B. Trying "all above" captions one
    # table (B gets Table 2); "all below" captions two, so it wins.
    from prooflayer.ingest.pdf import _attach_captions, _RawTable

    def table(y0, y1):
        return _RawTable(
            rows=[["a", "b"], ["c", "d"]],
            boxes=[[None, None], [None, None]],
            bbox=BoundingBox(x0=72, y0=y0, x1=300, y1=y1),
            header_rows=1,
        )

    tables = [table(100, 200), table(240, 300)]
    captions = [
        block("Table 2: first results.", 72, 210, 300, 222),
        block("Table 3: second results.", 72, 310, 300, 322),
        block("Tables are discussed below.", 72, 400, 300, 412),  # not a caption
    ]
    _attach_captions(tables, captions)
    assert [t.caption for t in tables] == ["Table 2: first results.", "Table 3: second results."]


def test_a_thick_ruling_line_does_not_invent_a_column():
    # With lines 1 point thick the table finder reports three columns: the middle line is
    # seen as a sliver 2 points wide with nothing in it. The parser drops text-free columns.
    table = PdfParser().parse(table_pdf(line_width=1.0), source_name="t.pdf").pages[0].tables[0]
    assert (table.n_rows, table.n_cols) == (3, 2)
    assert table.rows() == TABLE_ROWS


def test_tables_can_be_switched_off():
    page = PdfParser(tables=False).parse(table_pdf(), source_name="t.pdf").pages[0]
    assert page.tables == []
    assert "1070" in page.text  # the words are still there, as ordinary text


def test_parsed_pdf_works_with_a_chunker():
    # The proof that offsets are usable downstream: every chunk's text is the page text at
    # its spans.
    for data in (text_pdf(), two_column_pdf(), table_pdf()):
        document = PdfParser().parse(data, source_name="x.pdf")
        chunks = BlockChunker().chunk(document)
        assert chunks
        assert [chunk_problems(chunk, document) for chunk in chunks] == [[]] * len(chunks)


# ------------------------------------------------------------------ PDF without a text layer


class ScriptedOcr:
    """Answers with fixed lines and remembers every picture it was handed."""

    name = "scripted/1"

    def __init__(self, lines):
        self.lines = lines
        self.pictures = []

    def read(self, image_png: bytes) -> list[OcrLine]:
        self.pictures.append(image_png)
        return [
            OcrLine(text=t, bbox=BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1), confidence=conf)
            for t, (x0, y0, x1, y1), conf in self.lines
        ]


SCRIPT = [
    ("The pellet was sintered at 1070 C", (200, 400, 1000, 450), 0.95),
    ("for 2 hours in air.", (200, 455, 900, 505), 0.80),  # 5 pixels under line 1
    ("Density was 4.2 g/cm3.", (200, 800, 700, 850), 0.90),  # far below: its own block
]


def test_a_scanned_page_goes_to_ocr_and_boxes_come_back_in_points():
    ocr = ScriptedOcr(SCRIPT)
    document = PdfParser(ocr=ocr).parse(scanned_pdf(), source_name="scan.pdf")
    page = document.pages[0]

    # The engine got ONE picture: a PNG of the page at 200 dots per inch.
    # 612 points = 8.5 inches = 1700 pixels; 792 points = 11 inches = 2200 pixels.
    assert len(ocr.pictures) == 1
    png = ocr.pictures[0]
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", png[16:24]) == (1700, 2200)

    # One pixel is 72 / 200 = 0.36 points. Lines 1 and 2 are one paragraph:
    # x 200..1000 -> 72..360, y 400..505 -> 144..181.8. Line 3: 72..252, 288..306.
    assert [b.text for b in page.blocks] == [
        "The pellet was sintered at 1070 C for 2 hours in air.",
        "Density was 4.2 g/cm3.",
    ]
    first, second = page.blocks
    assert (first.bbox.x0, first.bbox.y0, first.bbox.x1, first.bbox.y1) == pytest.approx(
        (72, 144, 360, 181.8)
    )
    assert (second.bbox.x0, second.bbox.y0, second.bbox.x1, second.bbox.y1) == pytest.approx(
        (72, 288, 252, 306)
    )
    # Marked as OCR, and only as sure as the least sure line (0.80, not 0.95).
    assert {b.source for b in page.blocks} == {TextSource.ocr}
    assert (first.confidence, second.confidence) == (0.80, 0.90)
    assert {b.kind for b in page.blocks} == {BlockKind.text}  # no font, so no headings
    assert document.metadata["pages_ocr"] == "1"
    assert document.metadata["ocr_engine"] == "scripted/1"
    assert document.metadata["partial"] is False


def test_without_an_ocr_engine_a_scanned_page_is_reported_not_hidden():
    document = PdfParser().parse(scanned_pdf(), source_name="scan.pdf")
    assert document.pages[0].text == "" and document.pages[0].blocks == []
    assert document.metadata["pages_without_text"] == "1"
    assert document.metadata["partial"] is True


def test_ocr_that_reads_nothing_is_reported_too():
    document = PdfParser(ocr=ScriptedOcr([])).parse(scanned_pdf(), source_name="scan.pdf")
    assert document.metadata["pages_without_text"] == "1"
    assert document.metadata["partial"] is True
    assert document.metadata["pages_ocr"] == ""


def test_only_the_page_without_text_is_sent_to_ocr():
    ocr = ScriptedOcr(SCRIPT)
    document = PdfParser(ocr=ocr).parse(scanned_pdf(pages_before=1), source_name="mixed.pdf")
    assert len(ocr.pictures) == 1
    assert [b.source for b in document.pages[0].blocks] == [TextSource.native]
    assert {b.source for b in document.pages[1].blocks} == {TextSource.ocr}
    assert document.metadata["pages_ocr"] == "2"


def test_an_empty_page_is_not_a_scan():
    ocr = ScriptedOcr(SCRIPT)
    document = PdfParser(ocr=ocr).parse(blank_pdf(), source_name="blank.pdf")
    assert ocr.pictures == []  # nothing on the page, nothing to read
    assert document.metadata["partial"] is False
    assert document.pages[0].blocks == []


def test_real_ocr_reads_the_scanned_page():
    reason = ocr_unavailable_reason()
    if reason:
        pytest.skip(reason)
    document = PdfParser(ocr=RapidOcrEngine()).parse(scanned_pdf(), source_name="scan.pdf")
    page = document.pages[0]
    assert document.metadata["pages_ocr"] == "1"
    assert document.metadata["ocr_engine"].startswith("rapidocr-onnxruntime/")
    # OCR may misread a letter, so the test asks for the facts, not for every character.
    assert "1070" in page.text and "sintered" in page.text.lower()
    assert "titanium" in page.text.lower()
    first = page.blocks[0]
    assert first.source is TextSource.ocr and 0.5 < first.confidence <= 1.0
    # The line was drawn at x = 72 with its baseline at y = 100 in 14 point type.
    assert first.bbox.x0 == pytest.approx(72, abs=6)
    assert first.bbox.y0 < 100 < first.bbox.y1 + 3


# ------------------------------------------------------------------ bad PDFs


def test_bytes_that_are_not_a_pdf_are_refused():
    with pytest.raises(ValueError, match="not a PDF"):
        PdfParser().parse(b"%PDF-1.7 and then nothing useful", source_name="broken.pdf")
    with pytest.raises(ValueError, match="not a PDF"):
        PdfParser().parse(b"", source_name="empty.pdf")


def test_a_locked_pdf_is_refused_with_the_reason():
    with pytest.raises(ValueError, match="password"):
        PdfParser().parse(locked_pdf(), source_name="locked.pdf")


# ------------------------------------------------------------------ plain text

TEXT = (
    "# Sodium titanate\n\n"
    "The powder was milled\nfor six hours.\n\n"
    "BACKGROUND OF THE INVENTION\n\n"
    "Second paragraph.\f"
    "Page two text."
)


def test_plain_text_pages_blocks_and_headings():
    document = PlainTextParser().parse(TEXT.encode(), source_name="notes.txt")
    assert (document.parser, document.media_type) == ("plaintext/1", "text/plain")
    assert document.title == "Sodium titanate"
    first, second = document.pages
    assert [(b.kind.value, b.heading_level, b.text) for b in first.blocks] == [
        ("heading", 1, "Sodium titanate"),
        ("text", None, "The powder was milled for six hours."),
        ("heading", 2, "BACKGROUND OF THE INVENTION"),
        ("text", None, "Second paragraph."),
    ]
    # "Sodium titanate" is 15 characters; the blank line that joins blocks is 2.
    assert (first.blocks[1].char_start, first.blocks[1].char_end) == (17, 17 + 36)
    assert second.text == "Page two text."
    assert all(b.bbox is None for b in first.blocks)  # text has no layout


def test_plain_text_refuses_what_is_not_text():
    with pytest.raises(ValueError, match="UTF-8"):
        PlainTextParser().parse(b"\xff\xfe\xfa", source_name="x.txt")
    with pytest.raises(ValueError, match="binary"):
        PlainTextParser().parse(b"abc\x00def", source_name="x.bin")
    with pytest.raises(ValueError, match="no text"):
        PlainTextParser().parse(b" \n\n ", source_name="x.txt")


# ------------------------------------------------------------------ patent XML

MADE_UP_PATENT = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE us-patent-application SYSTEM "us-patent-application-v46-2022-02-17.dtd" [ ]>
<us-patent-application>
<us-bibliographic-data-application>
<publication-reference><document-id><country>US</country><doc-number>20990000009</doc-number>
<kind>A1</kind></document-id></publication-reference>
<invention-title>TEST ONLY made-up glass frit</invention-title>
</us-bibliographic-data-application>
<abstract><p>TEST ONLY. A frit fired at 850&deg;C &zzzz; invented for a test.</p></abstract>
<description>
<heading>EXAMPLES</heading>
<p>Table 1 gives the made-up batches.
<tables><table><tgroup cols="2">
<thead><row><entry>Batch</entry><entry>SiO<sub>2</sub> (wt %)</entry></row></thead>
<tbody><row><entry>F1</entry><entry>62</entry></row>
<row><entry>F2</entry><entry>58</entry></row></tbody>
</tgroup></table></tables>
</p>
</description>
<claims><claim><claim-text>1. A TEST frit comprising SiO<sub>2</sub>.</claim-text></claim></claims>
</us-patent-application>
"""


def test_patent_xml_keeps_sections_headings_and_a_table():
    document = PatentXmlParser().parse(MADE_UP_PATENT.encode(), source_name="frit.xml")
    assert document.parser == "patent-xml/1"
    assert document.title == "TEST ONLY made-up glass frit"
    assert document.metadata["publication_number"] == "US20990000009A1"
    [page] = document.pages
    assert [(b.kind.value, b.section, b.text) for b in page.blocks] == [
        ("heading", "title", "TEST ONLY made-up glass frit"),
        # &deg; is a name the reader knows; &zzzz; is not, and shows as the "unreadable" mark.
        ("text", "abstract", "TEST ONLY. A frit fired at 850°C � invented for a test."),
        ("heading", "description", "EXAMPLES"),
        ("text", "description", "Table 1 gives the made-up batches."),
        ("table", "description", "Batch | SiO2 (wt %)\nF1 | 62\nF2 | 58"),
        ("text", "claims", "1. A TEST frit comprising SiO2."),
    ]
    assert document.metadata["unknown_entities"] == 1
    [table] = page.tables
    assert (table.n_rows, table.n_cols, table.header_rows) == (3, 2, 1)
    assert table.rows() == [["Batch", "SiO2 (wt %)"], ["F1", "62"], ["F2", "58"]]
    assert document.span_text(cell_span(document, table, 2, 1)) == "58"
    assert all(cell.bbox is None for cell in table.cells)  # XML has no layout


def test_both_patent_xml_shapes_already_in_the_repository_are_read():
    # Red Book: a weekly file is many documents glued together, so it is cut first.
    parts = split_patent_xml((DATA / "TEST_redbook_two_apps.xml").read_bytes())
    assert len(parts) == 2
    red = PatentXmlParser().parse(parts[0], source_name="redbook-1.xml")
    assert [b.section for b in red.pages[0].blocks] == [
        "title",
        "abstract",
        "description",
        "description",
        "claims",
    ]
    assert "1300° C. for 2 h under argon" in red.pages[0].text
    assert red.metadata["publication_number"] == "US20990000001A1"

    st96 = PatentXmlParser().parse(
        (DATA / "TEST_st96_one_app.xml").read_bytes(), source_name="st96.xml"
    )
    assert [b.section for b in st96.pages[0].blocks] == [
        "title",
        "abstract",
        "description",
        "claims",
    ]
    assert st96.pages[0].blocks[-1].text == "A TEST anode comprising Na2Ti3O7."
    assert st96.metadata["publication_number"] == "US20990000003A1"


def test_patent_xml_refuses_what_it_cannot_read_safely():
    two = (DATA / "TEST_redbook_two_apps.xml").read_bytes()
    with pytest.raises(ValueError, match="more than one"):
        PatentXmlParser().parse(two, source_name="week.xml")
    with pytest.raises(ValueError, match="well-formed"):
        PatentXmlParser().parse(b"<a><b></a>", source_name="bad.xml")
    with pytest.raises(ValueError, match="no title"):
        PatentXmlParser().parse(b"<a><b>hello</b></a>", source_name="other.xml")
    bomb = b'<!DOCTYPE a [<!ENTITY x "xxxxxxxxxx">]><abstract><p>&x;</p></abstract>'
    with pytest.raises(ValueError, match="entities"):
        PatentXmlParser().parse(bomb, source_name="bomb.xml")


# ------------------------------------------------------------------ picking the parser


def test_the_parser_is_picked_from_the_bytes_not_the_name():
    assert parser_for(text_pdf()).name == "pymupdf/1"
    assert parser_for(MADE_UP_PATENT.encode()).name == "patent-xml/1"
    assert parser_for(b"just words").name == "plaintext/1"
    # A file NAMED .pdf that holds text is read as text.
    document = parse_bytes(b"Not really a PDF.", source_name="report.pdf")
    assert (document.parser, document.pages[0].text) == ("plaintext/1", "Not really a PDF.")


def test_every_parser_and_the_ocr_engine_fit_their_interfaces():
    for parser in (PdfParser(), PlainTextParser(), PatentXmlParser()):
        assert isinstance(parser, Parser)
    assert isinstance(RapidOcrEngine(), OcrEngine)  # building it loads no model
