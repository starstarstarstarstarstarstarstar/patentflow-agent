"""A table as text, and where each cell sits inside that text.

A table is stored twice on a page, on purpose:

- as a `Table` with cells, so a value keeps its row, its column and its box;
- as one block of the page text, so the table can be searched, chunked and quoted like any
  other text.

The functions here are the only place that knows how the block text is laid out. Because of
that, "which characters of the page are cell (2, 1)?" has an exact answer (`cell_span`).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from prooflayer.models import BoundingBox, Document, SourceSpan, Table, TableCell

CELL_JOIN = " | "
ROW_JOIN = "\n"

_SPACE = re.compile(r"\s+")


def clean_cell(text: str | None) -> str:
    """A cell's text on one line. A line break inside a cell becomes a space."""
    return _SPACE.sub(" ", text or "").strip()


def table_text(rows: Sequence[Sequence[str]]) -> str:
    """The table written out: cells joined by " | ", rows by a line break."""
    return ROW_JOIN.join(CELL_JOIN.join(row) for row in rows)


def cell_offsets(rows: Sequence[Sequence[str]]) -> dict[tuple[int, int], tuple[int, int]]:
    """For each (row, column): where its text starts and ends inside `table_text(rows)`.

    Worked by counting, never by searching for the cell's text: two cells may hold the same
    text, and a cell may contain a "|" of its own.
    """
    offsets: dict[tuple[int, int], tuple[int, int]] = {}
    cursor = 0
    for r, row in enumerate(rows):
        if r:
            cursor += len(ROW_JOIN)
        for c, text in enumerate(row):
            if c:
                cursor += len(CELL_JOIN)
            offsets[(r, c)] = (cursor, cursor + len(text))
            cursor += len(text)
    return offsets


def drop_empty_rows_and_columns(
    rows: Sequence[Sequence[str]], boxes: Sequence[Sequence[BoundingBox | None]]
) -> tuple[list[list[str]], list[list[BoundingBox | None]]]:
    """Remove every row and every column in which no cell has text.

    Why: the table finder treats a thick ruling line as two edges with a sliver between them
    and reports the sliver as a column of empty cells. A column with no text carries nothing
    a reader could cite, so dropping it loses no content. The price, said plainly: a column the
    author left empty on purpose disappears too, and the columns after it move one to the left.
    """
    keep_rows = [r for r, row in enumerate(rows) if any(row)]
    keep_cols = [c for c in range(len(rows[0]) if rows else 0) if any(row[c] for row in rows)]
    return (
        [[rows[r][c] for c in keep_cols] for r in keep_rows],
        [[boxes[r][c] for c in keep_cols] for r in keep_rows],
    )


def build_table(
    *,
    table_id: str,
    page_number: int,
    rows: Sequence[Sequence[str]],
    boxes: Sequence[Sequence[BoundingBox | None]] | None = None,
    header_rows: int = 0,
    bbox: BoundingBox | None = None,
    caption: str | None = None,
    block_id: str | None = None,
) -> Table:
    """A `Table` from a full grid of cell texts (and, when the source has layout, their boxes)."""
    cells = [
        TableCell(row=r, col=c, text=text, bbox=boxes[r][c] if boxes else None)
        for r, row in enumerate(rows)
        for c, text in enumerate(row)
    ]
    return Table(
        table_id=table_id,
        page_number=page_number,
        n_rows=len(rows),
        n_cols=len(rows[0]),
        cells=cells,
        header_rows=header_rows,
        bbox=bbox,
        caption=caption,
        block_id=block_id,
    )


def cell_span(document: Document, table: Table, row: int, col: int) -> SourceSpan | None:
    """The characters of the page that are the text of one cell, as a citable span.

    None for an empty cell (a span must hold at least one character) and for a table that has
    no block. The span carries the cell's own box, so a viewer can draw the rectangle.
    """
    if table.block_id is None:
        return None
    page = document.page(table.page_number)
    block = next(b for b in page.blocks if b.block_id == table.block_id)
    start, end = cell_offsets(table.rows())[(row, col)]
    if start == end:
        return None
    box = next((cell.bbox for cell in table.cells if (cell.row, cell.col) == (row, col)), None)
    return SourceSpan(
        document_id=document.document_id,
        page_number=table.page_number,
        char_start=block.char_start + start,
        char_end=block.char_start + end,
        bbox=box,
    )


def split_stacked_rows(
    rows: Sequence[Sequence[str | None]], boxes: Sequence[Sequence[BoundingBox | None]]
) -> tuple[list[list[str]], list[list[BoundingBox | None]]]:
    """Undo rows that the table finder merged because no line was ruled between them.

    Many printed tables rule a line under the header and at the bottom and nothing between
    the rows of the body. The finder then reports the whole body as ONE row whose cells hold
    several lines each: "UM\nUM\nUM" beside "0.0076\n0.0102\n0.0160".

    The rule: when EVERY cell of a row that has text has the same number k of lines, and k is
    2 or more, the row is cut into k rows. Each new cell gets an equal slice of the old cell's
    box, top to bottom. That slice is an estimate (rows are evenly spaced in nearly every
    table, but nothing checks it), good to about one row height.

    A row whose cells have different numbers of lines is left alone: there is no safe way to
    tell which line belongs to which row. A subscript counts as a line of its own for the
    finder ("CaSnS\n3"), so such rows stay merged. INGEST-LIMITS.md has the counts.
    """
    out_rows: list[list[str]] = []
    out_boxes: list[list[BoundingBox | None]] = []
    for row, row_boxes in zip(rows, boxes, strict=True):
        lines = [(text or "").strip().split("\n") for text in row]
        counts = {len(cell) for cell, text in zip(lines, row, strict=True) if (text or "").strip()}
        k = counts.pop() if len(counts) == 1 else 1
        if k < 2:
            out_rows.append([text or "" for text in row])
            out_boxes.append(list(row_boxes))
            continue
        for i in range(k):
            out_rows.append([cell[i] if len(cell) == k else "" for cell in lines])
            sliced: list[BoundingBox | None] = []
            for box in row_boxes:
                if box is None:
                    sliced.append(None)
                    continue
                step = (box.y1 - box.y0) / k
                sliced.append(
                    BoundingBox(
                        x0=box.x0, y0=box.y0 + i * step, x1=box.x1, y1=box.y0 + (i + 1) * step
                    )
                )
            out_boxes.append(sliced)
    return out_rows, out_boxes
