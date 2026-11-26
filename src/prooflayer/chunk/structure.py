"""The chunker: cuts a parsed document into pieces sized for search, without losing their place.

In plain words. A search index and a model's context window both want pieces of a few hundred
words, not a whole document. This file makes those pieces. The one promise it keeps: every
character of every chunk is a character of a page, and the chunk says which ones
(`Chunk.spans`). So a quote found in a chunk can always be pointed at on the page.

How it cuts:

1. Blocks are read in reading order. A heading is NOT copied into the text of a chunk. It is
   remembered, and each chunk carries the headings above it in `Chunk.heading_path`.
2. Paragraphs under the same headings are packed together until the size limit is reached.
   A paragraph longer than the limit is cut at the end of a sentence where one is in reach.
3. When a chunk is closed because it is full, the next chunk begins with the last words of the
   one before (the overlap). A sentence that falls on a cut is then whole in one of the two.
   The overlap is real page text with its own span, not a copy without an address.
4. A table is never mixed with paragraphs. It becomes one chunk, or, when it is too long,
   several chunks that each begin with the header rows, so every piece still says what its
   columns mean.
5. Some blocks are left out, and `skipped_blocks` lists them with the reason: text the parser
   marked as `other` (sideways print in the margin) and blocks of fewer than 4 characters
   (page numbers and the crumbs a formula breaks into: `docs/prooflayer/INGEST-LIMITS.md`).

What it does not do: it does not understand the text. It cannot tell a sentence end from the
full stop in "wt. %", so a cut may fall in the middle of a sentence. The overlap is the
protection against that, not a cure.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple

from prooflayer.ids import stable_id
from prooflayer.models import (
    SPAN_JOIN,
    Block,
    BlockKind,
    BoundingBox,
    Chunk,
    ChunkKind,
    Document,
    JsonScalar,
    Page,
    SourceSpan,
    Table,
)

CHUNKER_VERSION = 1

# Blocks with fewer characters than this are left out. Step 09 measured 261 blocks of 3
# characters or fewer in one paper: single symbols of formulas and page numbers.
MIN_BLOCK_CHARS = 4

# A "heading" longer than this is most likely a paragraph the parser took for a heading (bold
# first line, large font). Dropping a real paragraph from the text would lose evidence, so a
# long heading is kept as text.
MAX_HEADING_CHARS = 150

# An overlap shorter than this is not worth a span of its own.
MIN_OVERLAP_CHARS = 20

# The end of a sentence: a full stop, question mark, exclamation mark, semicolon or colon,
# then perhaps a closing quote or bracket, then white space.
_SENTENCE_END = re.compile(r"[.!?;:]['\")\]]*\s+")
_WHITE_SPACE = re.compile(r"\s+")


class Piece(NamedTuple):
    """A run of characters on one page. Chunks are packed from pieces, and each piece of a
    chunk becomes one `SourceSpan`."""

    page_number: int
    char_start: int
    char_end: int
    text: str
    bbox: BoundingBox | None

    @property
    def length(self) -> int:
        return self.char_end - self.char_start


class SkippedBlock(NamedTuple):
    block: Block
    reason: str  # "kind_other" or "too_short"


def skip_reason(block: Block) -> str | None:
    """Why the chunker leaves this block out, or None when it is used."""
    if block.kind is BlockKind.other:
        return "kind_other"
    # Only ordinary text is dropped for being short. A heading may be one word ("Aim", "Use")
    # and a table may be one small cell: both are kept. See DEBUGGING-NOTES entry 7.
    if block.kind is BlockKind.text and len(block.text.strip()) < MIN_BLOCK_CHARS:
        return "too_short"
    return None


def skipped_blocks(document: Document) -> list[SkippedBlock]:
    """Every block that will be in no chunk, with the reason. Nothing is dropped in silence."""
    found = []
    for page in document.pages:
        for block in page.blocks:
            reason = skip_reason(block)
            if reason is not None:
                found.append(SkippedBlock(block, reason))
    return found


def is_heading(block: Block) -> bool:
    return block.kind is BlockKind.heading and len(block.text) <= MAX_HEADING_CHARS


def split_text(text: str, limit: int) -> list[tuple[int, int]]:
    """Cut a text into slices `(start, end)` of at most `limit` characters each.

    Each slice begins and ends on a character that is not white space. The cut is put, in this
    order of preference: after the last sentence end in reach, at the last white space in
    reach, or (one very long "word") exactly at the limit. A cut in the first half of the
    reach is not taken, because it would leave a crumb.
    """
    if limit < 1:
        raise ValueError("the size limit must be at least 1 character")
    slices: list[tuple[int, int]] = []
    start, total = 0, len(text)
    while start < total:
        while start < total and text[start].isspace():
            start += 1
        if start >= total:
            break
        if total - start <= limit:
            end = total
        else:
            window = text[start : start + limit]
            # `limit + 1` characters are looked at for white space: a word that ends exactly at
            # the limit may stay whole.
            reach = text[start : start + limit + 1]
            end = start + limit
            # The cut goes after the full stop AND after a closing quote or bracket behind it:
            # the match without its white space is exactly that.
            sentence_cuts = [
                m.start() + len(m.group().rstrip()) for m in _SENTENCE_END.finditer(reach)
            ]
            space_cuts = [m.start() for m in _WHITE_SPACE.finditer(reach)]
            for cuts in (sentence_cuts, space_cuts):
                good = [c for c in cuts if limit // 2 <= c <= len(window)]
                if good:
                    end = start + good[-1]
                    break
        trimmed = end
        while trimmed > start and text[trimmed - 1].isspace():
            trimmed -= 1
        slices.append((start, trimmed))
        start = end
    return slices


def _joined_length(pieces: Sequence[Piece]) -> int:
    """How long the chunk text will be: the pieces plus one join between each two."""
    return sum(p.length for p in pieces) + len(SPAN_JOIN) * max(len(pieces) - 1, 0)


def _tail_of(piece: Piece, budget: int) -> Piece | None:
    """The last `budget` characters of a piece, moved forward to begin at a whole word."""
    if piece.length <= budget:
        return piece
    offset = piece.length - budget
    # Do not begin in the middle of a word: go on to the next white space, then past it.
    if not piece.text[offset - 1].isspace():
        while offset < piece.length and not piece.text[offset].isspace():
            offset += 1
    while offset < piece.length and piece.text[offset].isspace():
        offset += 1
    if piece.length - offset < MIN_OVERLAP_CHARS:
        return None
    return Piece(
        piece.page_number,
        piece.char_start + offset,
        piece.char_end,
        piece.text[offset:],
        piece.bbox,
    )


def overlap_tail(previous: Sequence[Piece], budget: int) -> list[Piece]:
    """The end of the chunk before, at most `budget` characters, as pieces of page text."""
    if budget < MIN_OVERLAP_CHARS or not previous:
        return []
    last = previous[-1]
    if last.length > budget:
        tail = _tail_of(last, budget)
        return [tail] if tail is not None else []
    # The last piece fits whole. Take whole pieces before it too, while they fit. The chunk
    # before is never repeated in full: at least its first piece stays behind.
    taken = [last]
    for piece in reversed(previous[1:-1]):
        if _joined_length([piece, *taken]) > budget:
            break
        taken.insert(0, piece)
    return taken


def pack(
    pieces: Sequence[Piece], max_chars: int, overlap_chars: int
) -> list[tuple[list[Piece], int]]:
    """Group pieces into chunks of at most `max_chars`. Returns `(pieces, overlap length)`.

    The overlap length is how many characters at the start of the chunk repeat the end of the
    chunk before (0 for the first). The overlap is made smaller, down to none, when the next
    piece would not fit beside it: the size limit always wins.
    """
    groups: list[tuple[list[Piece], int]] = []
    current: list[Piece] = []
    carried = 0
    for piece in pieces:
        if current and _joined_length([*current, piece]) > max_chars:
            groups.append((current, carried))
            room = max_chars - piece.length - len(SPAN_JOIN)
            tail = overlap_tail(current, min(overlap_chars, room))
            current, carried = list(tail), _joined_length(tail)
        current.append(piece)
    if current:
        groups.append((current, carried))
    return groups


class StructureChunker:
    """Chunks by heading and paragraph, with a size limit and an overlap; tables on their own.

    `max_chars` is the most characters a chunk of text may have. The default, 1200, is about
    200 English words: small enough that a model can be handed ten of them, large enough to
    hold a paragraph. It is a starting value, not a measured optimum (no experiment has
    compared sizes yet).
    """

    def __init__(self, *, max_chars: int = 1200, overlap_chars: int = 150) -> None:
        if max_chars < 100:
            raise ValueError("max_chars must be at least 100")
        if not 0 <= overlap_chars <= max_chars // 2:
            raise ValueError("overlap_chars must be between 0 and half of max_chars")
        self.max_chars = max_chars
        self.overlap_chars = overlap_chars
        # The two numbers are part of the name because they change what comes out. Chunk ids
        # are made from the name, so chunks cut at 800 never share an id with chunks cut at 1200.
        self.name = f"structure/{CHUNKER_VERSION}:{max_chars}:{overlap_chars}"

    # ------------------------------------------------------------------ the public method

    def chunk(self, document: Document) -> list[Chunk]:
        chunks: list[Chunk] = []
        headings: list[tuple[int, str]] = []  # (level, words), outermost first
        section: str | None = None
        pending: list[Piece] = []  # paragraphs waiting to be packed, all under `pending_path`
        pending_path: list[str] = []

        def path() -> list[str]:
            return ([section] if section else []) + [words for _, words in headings]

        def flush() -> None:
            for pieces, carried in pack(pending, self.max_chars, self.overlap_chars):
                chunks.append(
                    self._make(
                        document,
                        len(chunks),
                        pieces,
                        ChunkKind.text,
                        pending_path,
                        metadata={"overlap_chars": carried},
                    )
                )
            pending.clear()

        for page in document.pages:
            for block in page.blocks:
                if skip_reason(block) is not None:
                    continue
                if block.section != section:
                    # Patent XML names the part a block is in (abstract, description, claims).
                    # A heading of the description says nothing about the claims.
                    flush()
                    section, headings = block.section, []
                if is_heading(block):
                    flush()
                    level = block.heading_level or 1
                    while headings and headings[-1][0] >= level:
                        headings.pop()
                    headings.append((level, block.text))
                    continue
                if block.kind is BlockKind.table:
                    flush()
                    for pieces, metadata in self._table_groups(page, block):
                        chunks.append(
                            self._make(
                                document,
                                len(chunks),
                                pieces,
                                ChunkKind.table,
                                path(),
                                metadata=metadata,
                                table_id=block.table_id,
                            )
                        )
                    continue
                if path() != pending_path:
                    flush()
                    pending_path = path()
                for start, end in split_text(block.text, self.max_chars):
                    pending.append(
                        Piece(
                            block.page_number,
                            block.char_start + start,
                            block.char_start + end,
                            block.text[start:end],
                            block.bbox,
                        )
                    )
        flush()
        return chunks

    # ------------------------------------------------------------------------------ tables

    def _table_groups(
        self, page: Page, block: Block
    ) -> list[tuple[list[Piece], dict[str, JsonScalar]]]:
        """The chunks of one table, each as its pieces (one per row) and its metadata."""
        table = _table_of(page, block)
        rows: list[tuple[int, Piece]] = []  # (row number, the row as a piece of the page)
        cursor = 0
        for number, line in enumerate(block.text.split("\n")):
            if line.strip():
                rows.append(
                    (
                        number,
                        Piece(
                            block.page_number,
                            block.char_start + cursor,
                            block.char_start + cursor + len(line),
                            line,
                            _row_box(table, number) or block.bbox,
                        ),
                    )
                )
            cursor += len(line) + 1
        if not rows:
            return []

        # The parser writes one row per line. If the two counts differ, the row numbers of the
        # `Table` cannot be trusted for this text, so no line is treated as a header.
        lines_match = table is not None and table.n_rows == block.text.count("\n") + 1
        header_rows = table.header_rows if (table is not None and lines_match) else 0
        base: dict[str, JsonScalar] = {"header_rows": header_rows}
        if table is not None and table.caption:
            base["caption"] = table.caption

        if len(block.text) <= self.max_chars:
            # The whole table fits: one chunk, one span over the whole block.
            whole = Piece(
                block.page_number, block.char_start, block.char_end, block.text, block.bbox
            )
            return [
                (
                    [whole],
                    {**base, "first_row": 0, "last_row": rows[-1][0], "header_repeated": False},
                )
            ]

        header = [piece for number, piece in rows if number < header_rows]
        body = [(number, piece) for number, piece in rows if number >= header_rows]
        # A header that takes more than half the room is not repeated: there would be no room
        # left for the rows it describes.
        if _joined_length(header) > self.max_chars // 2:
            body, header = rows, []
        groups: list[tuple[list[Piece], dict[str, JsonScalar]]] = []
        current: list[tuple[int, Piece]] = []

        def close() -> None:
            pieces = [*header, *(piece for _, piece in current)]
            metadata = {
                **base,
                "first_row": current[0][0],
                "last_row": current[-1][0],
                "header_repeated": bool(header),
            }
            if _joined_length(pieces) > self.max_chars:
                metadata["oversize"] = True  # one row alone is longer than the limit
            groups.append((pieces, metadata))

        for number, piece in body:
            candidate = [*header, *(p for _, p in current), piece]
            if current and _joined_length(candidate) > self.max_chars:
                close()
                current = []
            current.append((number, piece))
        if current:
            close()
        return groups

    # ------------------------------------------------------------------------- one chunk

    def _make(
        self,
        document: Document,
        ordinal: int,
        pieces: Sequence[Piece],
        kind: ChunkKind,
        heading_path: Sequence[str],
        *,
        metadata: dict[str, JsonScalar],
        table_id: str | None = None,
    ) -> Chunk:
        return Chunk(
            chunk_id=stable_id("chk", document.document_id, self.name, ordinal),
            document_id=document.document_id,
            ordinal=ordinal,
            kind=kind,
            text=SPAN_JOIN.join(piece.text for piece in pieces),
            spans=[
                SourceSpan(
                    document_id=document.document_id,
                    page_number=piece.page_number,
                    char_start=piece.char_start,
                    char_end=piece.char_end,
                    bbox=piece.bbox,
                )
                for piece in pieces
            ],
            heading_path=list(heading_path),
            table_id=table_id,
            chunker=self.name,
            metadata=metadata,
        )


def _table_of(page: Page, block: Block) -> Table | None:
    for table in page.tables:
        if table.table_id == block.table_id:
            return table
    return None


def _row_box(table: Table | None, row: int) -> BoundingBox | None:
    """The box around one row of a table, when the cells know where they are on the page."""
    if table is None:
        return None
    return BoundingBox.around(c.bbox for c in table.cells if c.row == row and c.bbox is not None)


def coverage(document: Document, chunks: Sequence[Chunk]) -> dict[str, int]:
    """Count where the characters of a document went. White space is not counted.

    `in_chunks` + `in_headings` + `skipped` + `unaccounted` = `total`. `unaccounted` should be
    0: it would be text that is in no chunk, is not a heading and was not skipped for a
    stated reason.
    """
    marks = {page.page_number: bytearray(len(page.text)) for page in document.pages}
    # 1 = in a chunk, 2 = a heading, 3 = skipped. A chunk wins over the other two.
    for page in document.pages:
        for block in page.blocks:
            value = 3 if skip_reason(block) is not None else 2 if is_heading(block) else 0
            if value:
                for i in range(block.char_start, block.char_end):
                    marks[page.page_number][i] = value
    for chunk in chunks:
        for span in chunk.spans:
            for i in range(span.char_start, span.char_end):
                marks[span.page_number][i] = 1
    counts = {"total": 0, "in_chunks": 0, "in_headings": 0, "skipped": 0, "unaccounted": 0}
    names = {0: "unaccounted", 1: "in_chunks", 2: "in_headings", 3: "skipped"}
    for page in document.pages:
        for character, mark in zip(page.text, marks[page.page_number]):
            if not character.isspace():
                counts["total"] += 1
                counts[names[mark]] += 1
    return counts
