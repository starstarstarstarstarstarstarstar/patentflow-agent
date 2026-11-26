"""Ingest: bytes of a file in, a `Document` out.

Three parsers, one data model:

- `PdfParser`: PDF with PyMuPDF. Blocks in reading order with page and box, headings, tables
  with cells, OCR for a page that has no text (`RapidOcrEngine`, or any `OcrEngine`).
- `PlainTextParser`: UTF-8 text.
- `PatentXmlParser`: one patent document in Red Book or ST.96 XML.

`parse_bytes` picks the parser by looking at the first bytes of the file, never at its name:
a file called `report.pdf` that is really a web page is not handed to the PDF parser.
"""

from __future__ import annotations

from prooflayer.ingest.ocr import RapidOcrEngine, ocr_unavailable_reason
from prooflayer.ingest.patent_xml import PatentXmlParser, split_patent_xml
from prooflayer.ingest.pdf import PdfParser
from prooflayer.ingest.tables import cell_offsets, cell_span, table_text
from prooflayer.ingest.text import PlainTextParser
from prooflayer.interfaces import OcrEngine, Parser
from prooflayer.models import Document

__all__ = [
    "PatentXmlParser",
    "PdfParser",
    "PlainTextParser",
    "RapidOcrEngine",
    "cell_offsets",
    "cell_span",
    "ocr_unavailable_reason",
    "parse_bytes",
    "parser_for",
    "split_patent_xml",
    "table_text",
]


def parser_for(data: bytes, *, ocr: OcrEngine | None = None) -> Parser:
    """The parser that fits these bytes: PDF, XML, or else plain text."""
    start = data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n")
    if start.startswith(b"%PDF-"):
        return PdfParser(ocr=ocr)
    if start.startswith(b"<"):
        return PatentXmlParser()
    return PlainTextParser()


def parse_bytes(
    data: bytes, *, source_name: str, collection: str = "default", ocr: OcrEngine | None = None
) -> Document:
    """Parse a file whose kind is not known in advance. `ValueError` when nothing can read it."""
    return parser_for(data, ocr=ocr).parse(data, source_name=source_name, collection=collection)
