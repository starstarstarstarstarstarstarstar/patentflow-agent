"""Make the small PDF the end-to-end tests upload: cloud/web/e2e/fixtures/sample.pdf.

    .venv/bin/python cloud/web/e2e/fixtures/make_sample.py

The text below was written for this test. Nothing in it is a real measurement or a real
document, and it says so on its first page. It is kept in the repository (a few kilobytes)
so the tests need no download and no file that belongs to somebody else.
"""

from __future__ import annotations

from pathlib import Path

import fitz  # PyMuPDF

PAGES = [
    (
        "Sample report for automated tests",
        [
            "This document was written for the automated tests of ProofLayer Cloud. "
            "Nothing in it is a real measurement, and no real product is described.",
            "The invented coating was cured at 180 degrees Celsius for 45 minutes in a "
            "small test oven, and the invented panel was then cooled in still air.",
            "After curing, the invented coating kept 92 percent of its gloss when it was "
            "rubbed 500 times with a dry cloth under a load of 2 kilograms.",
        ],
    ),
    (
        "Method used in the invented example",
        [
            "Each invented panel was cleaned with water and dried for 10 minutes before "
            "the coating was sprayed on in two thin layers of equal weight.",
            "The thickness of the dry layer was measured at five places on every panel, "
            "and the mean thickness reported in this sample is 40 micrometres.",
        ],
    ),
]


def main() -> None:
    document = fitz.open()
    for title, paragraphs in PAGES:
        page = document.new_page()  # A4, portrait
        page.insert_text((72, 90), title, fontsize=16)
        top = 130
        for paragraph in paragraphs:
            page.insert_textbox(fitz.Rect(72, top, 523, top + 80), paragraph, fontsize=11)
            top += 95
    out = Path(__file__).with_name("sample.pdf")
    document.save(out, garbage=4, deflate=True)
    print(f"wrote {out} ({out.stat().st_size} bytes, {len(PAGES)} pages)")


if __name__ == "__main__":
    main()
