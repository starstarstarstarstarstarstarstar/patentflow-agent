"""Parse the sample PDFs and write down what came out, so a person can judge it.

    .venv/bin/python -I benchmarks/prooflayer/ingest_samples.py data/samples/*/*.pdf

For each file it prints counts (pages, blocks, headings, tables, seconds) and writes, under
var/prooflayer/ingest/ (not in git):

- `<name>.json`: every heading and every table the parser found;
- `<name>-pN.txt`: the text of chosen pages, one numbered block after another;
- `<name>-pN.png`: a picture of the same pages with a red box and a number on every block, in
  the order the parser read them. Looking at these pictures is how
  docs/prooflayer/INGEST-LIMITS.md was written.

It measures nothing about quality by itself. "Captions that say Table N" is a count of text
patterns, used only to notice tables the finder missed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import pymupdf

from prooflayer.ingest import PdfParser, RapidOcrEngine, ocr_unavailable_reason

OUT = Path(__file__).resolve().parents[2] / "var" / "prooflayer" / "ingest"
CAPTION = re.compile(r"^(?:table|tab\.)\s*([0-9]+|[ivxlc]+)\b", re.IGNORECASE)
RED, BLUE = (0.85, 0.1, 0.1), (0.1, 0.2, 0.85)


def picture(pdf_bytes: bytes, page, target: Path) -> None:
    """Draw every block's box and its place in the reading order on a copy of the page."""
    pdf = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    sheet = pdf[page.page_number - 1]
    for block in page.blocks:
        box = block.bbox
        colour = BLUE if block.kind.value in ("table", "heading") else RED
        sheet.draw_rect(pymupdf.Rect(box.x0, box.y0, box.x1, box.y1), color=colour, width=0.6)
        label = f"{block.order}" + {"heading": "H", "table": "T", "other": "o"}.get(
            block.kind.value, ""
        )
        sheet.insert_text((box.x0 - 14, box.y0 + 7), label, fontsize=7, color=colour)
    sheet.get_pixmap(dpi=110).save(target)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("pdfs", nargs="+", type=Path)
    parser.add_argument("--pages", default="1,2,3", help="pages to write out as text and picture")
    args = parser.parse_args()
    wanted = [int(n) for n in args.pages.split(",")]
    OUT.mkdir(parents=True, exist_ok=True)
    ocr = None if ocr_unavailable_reason() else RapidOcrEngine()

    for path in args.pdfs:
        data = path.read_bytes()
        started = time.perf_counter()
        document = PdfParser(ocr=ocr).parse(data, source_name=path.name)
        seconds = time.perf_counter() - started
        blocks = [b for page in document.pages for b in page.blocks]
        tables = [t for page in document.pages for t in page.tables]
        caption_numbers = sorted(
            {m.group(1).lower() for b in blocks if (m := CAPTION.match(b.text))}
        )
        facts = {
            "file": path.name,
            "title": document.title,
            "pages": len(document.pages),
            "seconds": round(seconds, 2),
            "characters": sum(len(p.text) for p in document.pages),
            "blocks": dict(Counter(b.kind.value for b in blocks)),
            "blocks_of_3_characters_or_fewer": sum(len(b.text) <= 3 for b in blocks),
            "unreadable_marks": sum(p.text.count("�") for p in document.pages),
            "tables_found": len(tables),
            "distinct_captions_that_say_table_n": caption_numbers,
            "tables_with_a_caption": sum(t.caption is not None for t in tables),
            "metadata": document.metadata,
            "headings": [
                [b.page_number, b.heading_level, b.text[:90]]
                for b in blocks
                if b.kind.value == "heading"
            ],
            "tables": [
                {
                    "page": t.page_number,
                    "rows": t.n_rows,
                    "cols": t.n_cols,
                    "caption": (t.caption or "")[:70],
                    "first_rows": t.rows()[:3],
                }
                for t in tables
            ],
        }
        (OUT / f"{path.stem}.json").write_text(
            json.dumps(facts, indent=1, ensure_ascii=False), encoding="utf-8"
        )
        for number in wanted:
            if number > len(document.pages):
                continue
            page = document.page(number)
            lines = [
                f"[{b.order} {b.kind.value}{b.heading_level or ''}] {b.text}" for b in page.blocks
            ]
            (OUT / f"{path.stem}-p{number}.txt").write_text(
                "\n".join(lines) + "\n", encoding="utf-8"
            )
            picture(data, page, OUT / f"{path.stem}-p{number}.png")
        short = {k: v for k, v in facts.items() if k not in ("headings", "tables")}
        print(json.dumps(short, ensure_ascii=False))
        print(
            f"  headings: {len(facts['headings'])}; first 12: {[h[2][:38] for h in facts['headings'][:12]]}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
