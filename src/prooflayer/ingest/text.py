"""Plain text to `Document`.

Plain text has no layout, so blocks have no box. What it does have is kept:

- a form feed character (the old "new page" mark) starts a new page;
- a blank line ends a block;
- a block that starts with "#" marks (Markdown) is a heading, and so is a short line in
  capital letters, which is how patent text marks its parts ("BACKGROUND OF THE INVENTION").

The page text is built from the blocks (`page_from_blocks`), not copied from the file: line
breaks inside a paragraph become spaces. Offsets point into that page text.
"""

from __future__ import annotations

import re

from prooflayer.ids import document_id_for, sha256_hex
from prooflayer.ingest.layout import join_lines
from prooflayer.models import BlockDraft, BlockKind, Document, page_from_blocks

_BLANK_LINE = re.compile(r"\n[ \t]*\n")
_HASHES = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
CAPITALS_HEADING_MAX_CHARS = 80


def _draft(part: str) -> BlockDraft | None:
    lines = [line for line in part.split("\n") if line.strip()]
    if not lines:
        return None
    if len(lines) == 1:
        marked = _HASHES.match(lines[0].strip())
        if marked:
            return BlockDraft(
                text=marked.group(2), kind=BlockKind.heading, heading_level=len(marked.group(1))
            )
        line = lines[0].strip()
        letters = [ch for ch in line if ch.isalpha()]
        if (
            len(letters) >= 3
            and len(line) <= CAPITALS_HEADING_MAX_CHARS
            and all(ch.isupper() for ch in letters)
            and not line.endswith((".", ";", ","))
        ):
            return BlockDraft(text=line, kind=BlockKind.heading, heading_level=2)
    return BlockDraft(text=join_lines(lines))


class PlainTextParser:
    """`Parser` for UTF-8 text."""

    name = "plaintext/1"
    media_type = "text/plain"

    def parse(self, data: bytes, *, source_name: str, collection: str = "default") -> Document:
        try:
            # "utf-8-sig" also accepts the invisible mark some editors put at the start.
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError(f"{source_name} is not UTF-8 text") from error
        if "\x00" in text:
            raise ValueError(f"{source_name} holds zero bytes: a binary file, not text")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            raise ValueError(f"{source_name} holds no text")

        digest = sha256_hex(data)
        document_id = document_id_for(collection, digest)
        pages = []
        for number, page_text in enumerate(text.split("\f"), start=1):
            drafts = [d for d in map(_draft, _BLANK_LINE.split(page_text)) if d is not None]
            pages.append(page_from_blocks(document_id, number, drafts))
        headings = [b for p in pages for b in p.blocks if b.kind is BlockKind.heading]
        return Document(
            document_id=document_id,
            collection=collection,
            title=headings[0].text if headings else source_name,
            source_name=source_name,
            media_type=self.media_type,
            sha256=digest,
            parser=self.name,
            pages=pages,
        )
