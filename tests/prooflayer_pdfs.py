"""Small PDFs made on the spot for the ingest tests.

Why make them in the test and not keep files: every number a test expects (where a heading
sits, where a table line is) is then written a few lines away from the code that put it there.
A reader can check the expected value by hand, which is the point of the test.

All pages are US letter: 612 x 792 points. PyMuPDF puts the origin at the top-left corner.
`insert_text((x, y), ...)` starts the text at x with its BASELINE (the line letters stand on)
at y.
"""

import pymupdf

WIDTH, HEIGHT = 612, 792

PARAGRAPH = (
    "The pellet was pressed at 200 MPa and sintered at 1070 C for 2 hours in air. "
    "After cooling, the density was measured by the Archimedes method in water."
)
LONG_BOLD = (
    "This whole paragraph is set in bold type for emphasis and it runs on long enough, "
    "well past one hundred and fifty characters, that nobody would call it a heading at all."
)


def new_pdf():
    document = pymupdf.open()
    return document, document.new_page(width=WIDTH, height=HEIGHT)


def text_pdf() -> bytes:
    """A heading in 18 point bold, a paragraph in 10 point, two smaller headings, bold prose."""
    document, page = new_pdf()
    page.insert_text((72, 100), "Sintering", fontsize=18, fontname="hebo")
    page.insert_textbox(pymupdf.Rect(72, 120, 540, 200), PARAGRAPH, fontsize=10, fontname="helv")
    page.insert_text((72, 240), "2.1 Powder preparation", fontsize=12, fontname="hebo")
    page.insert_text((72, 280), "Results", fontsize=10, fontname="hebo")
    page.insert_textbox(pymupdf.Rect(72, 300, 540, 380), LONG_BOLD, fontsize=10, fontname="hebo")
    return document.tobytes()


TITLE = "A study of sintering temperature and its effect on the density of titanate pellets"
LEFT_1 = "Left one. The powder was milled for six hours."
LEFT_2 = "Left two. It was then dried at 120 C overnight."
RIGHT_1 = "Right one. Pellets were pressed at 200 MPa."
RIGHT_2 = "Right two. Sintering followed at 1070 C."
FOOTER = "Footer note: this line runs across both columns of the page on purpose, to end them."


def two_column_pdf() -> bytes:
    """A wide title, two columns of two paragraphs each, a wide footer.

    Two traps are built in. The pieces are written into the file in a scrambled order, and the
    right column starts 2 points HIGHER than the left one. Sorting by height alone reads
    "Right one" before "Left one".
    """
    document, page = new_pdf()

    def box(x0, y0, x1, y1, words, size=10):
        page.insert_textbox(pymupdf.Rect(x0, y0, x1, y1), words, fontsize=size, fontname="helv")

    box(320, 210, 540, 270, RIGHT_2)
    box(72, 700, 540, 730, FOOTER)
    box(72, 200, 290, 260, LEFT_2)
    box(72, 50, 540, 100, TITLE, size=14)
    box(320, 118, 540, 180, RIGHT_1)
    box(72, 120, 290, 180, LEFT_1)
    return document.tobytes()


TABLE_X = [72, 200, 330]  # the three vertical lines
TABLE_Y = [400, 420, 440, 460]  # the four horizontal lines
TABLE_ROWS = [["Sample", "Temp (C)"], ["A", "1070"], ["B", "1100"]]
CAPTION = "Table 1. Sintering temperatures."
INTRO = "The table below lists the two samples."


def table_pdf(line_width: float = 0.5) -> bytes:
    """A sentence, a caption, and a ruled table of 3 rows and 2 columns.

    Each cell's text starts 4 points right of its left line, baseline 14 points under its top
    line. So "1070" (row 1, column 1) starts at x = 204 with its baseline at y = 434.
    """
    document, page = new_pdf()
    page.insert_text((72, 300), INTRO, fontsize=10, fontname="helv")
    page.insert_text((72, 390), CAPTION, fontsize=10, fontname="helv")
    for x in TABLE_X:
        page.draw_line((x, TABLE_Y[0]), (x, TABLE_Y[-1]), width=line_width)
    for y in TABLE_Y:
        page.draw_line((TABLE_X[0], y), (TABLE_X[-1], y), width=line_width)
    for r, row in enumerate(TABLE_ROWS):
        for c, words in enumerate(row):
            page.insert_text((TABLE_X[c] + 4, TABLE_Y[r] + 14), words, fontsize=10, fontname="helv")
    return document.tobytes()


SCAN_LINE_1 = "The pellet was sintered at 1070 C for 2 hours."
SCAN_LINE_2 = "A second line about titanium dioxide powder."


def scanned_pdf(pages_before: int = 0) -> bytes:
    """A page that is ONE PICTURE of text: what a scanner produces. No text layer at all.

    `pages_before` puts that many ordinary text pages in front of it.
    """
    source, page = new_pdf()
    page.insert_text((72, 100), SCAN_LINE_1, fontsize=14, fontname="helv")
    page.insert_text((72, 130), SCAN_LINE_2, fontsize=14, fontname="helv")
    picture = page.get_pixmap(dpi=150).tobytes("png")

    document = pymupdf.open()
    for _ in range(pages_before):
        first = document.new_page(width=WIDTH, height=HEIGHT)
        first.insert_text((72, 100), "An ordinary page with real text.", fontsize=10)
    scan = document.new_page(width=WIDTH, height=HEIGHT)
    scan.insert_image(scan.rect, stream=picture)
    return document.tobytes()


def blank_pdf() -> bytes:
    document, _page = new_pdf()
    return document.tobytes()


def locked_pdf() -> bytes:
    document, page = new_pdf()
    page.insert_text((72, 100), "secret", fontsize=10)
    return document.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="open-me", owner_pw="owner"
    )


def hyphen_pdf() -> bytes:
    """A paragraph whose lines are broken by hand, twice at a hyphen.

    "effi-" + "cient": the typesetter broke a word. The same paragraph spells "efficient" in
    full, so the parser may remove that hyphen. "high-" + "entropy": the hyphen belongs to
    the word, and "highentropy" is spelt nowhere, so it must stay.
    """
    document, page = new_pdf()
    lines = ["The process is effi-", "cient and the high-", "entropy alloy is efficient."]
    for i, words in enumerate(lines):
        page.insert_text((72, 100 + 12 * i), words, fontsize=10, fontname="helv")
    return document.tobytes()
