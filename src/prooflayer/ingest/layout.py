"""Reading order and headings, worked out from boxes alone.

Nothing in this file knows what a PDF is. It gets rectangles with text and font facts and
returns them in the order a person would read them. That is on purpose: the rules can be tested
with numbers written by hand, and the same rules serve text from the file and text from OCR.

The rules are simple and they are wrong on some pages. `docs/prooflayer/INGEST-LIMITS.md` lists
the cases found on real papers. Read it before trusting the order on a new kind of document.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from collections.abc import Set as Set
from dataclasses import dataclass

# A block that reaches this far (as a share of the page width) past BOTH sides of the middle of
# the page is "wide": a title, a full-width figure caption, a footer.
WIDE_MARGIN = 0.05
# One block alone counts as a column only when it holds at least this many characters.
COLUMN_MIN_CHARS = 200
# Two blocks whose tops are this close (in points) are on the same line.
SAME_LINE_POINTS = 3.0
# Two lines of ONE block that sit this far apart sideways (in points) are not one paragraph:
# they are two columns that the PDF library glued together. A space between words in 10 point
# type is about 3 points; the gap between two columns is 12 or more.
SIDE_BY_SIDE_GAP = 8.0
# A heading is bigger than the body text by at least these factors.
HEADING_1_FACTOR = 1.5
HEADING_2_FACTOR = 1.15
# A heading is short. A whole paragraph in bold is emphasis, not a heading.
BOLD_HEADING_FACTOR = 0.85
# A heading holds at least one word of three letters (any alphabet).
_WORD = re.compile(r"[^\W\d_]{3,}")
HEADING_MAX_CHARS = 150
HEADING_MAX_LINES = 3


@dataclass(frozen=True)
class RawBlock:
    """A piece of a page before anybody has decided where it belongs.

    The box is (x0, y0, x1, y1) in points, origin top-left, y downward.
    """

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    font_size: float = 0.0  # the size most of its characters have; 0 = unknown (OCR)
    bold: bool = False  # True only when EVERY character is bold
    n_lines: int = 1
    ref: int = -1  # the caller's own number for this block, carried through untouched


def _rows_then_left_to_right(blocks: Sequence[RawBlock]) -> list[RawBlock]:
    """Top to bottom; blocks that start on the same line go left to right."""
    by_top = sorted(blocks, key=lambda b: (b.y0, b.x0))
    ordered: list[RawBlock] = []
    row: list[RawBlock] = []
    for block in by_top:
        # Compare with the FIRST block of the row, so a slow drift down the page cannot chain
        # ten lines into one "row".
        if row and block.y0 - row[0].y0 > SAME_LINE_POINTS:
            ordered.extend(sorted(row, key=lambda b: b.x0))
            row = []
        row.append(block)
    ordered.extend(sorted(row, key=lambda b: b.x0))
    return ordered


def split_columns(
    blocks: Sequence[RawBlock], page_width: float
) -> tuple[list[RawBlock], list[RawBlock], list[RawBlock]]:
    """Sort blocks into (left of the middle, right of the middle, wide)."""
    middle = page_width / 2
    margin = page_width * WIDE_MARGIN
    left, right, wide = [], [], []
    for block in blocks:
        if block.x1 <= middle + margin and block.x0 < middle - margin:
            left.append(block)
        elif block.x0 >= middle - margin:
            right.append(block)
        else:
            wide.append(block)
    return left, right, wide


def is_two_column(
    left: Sequence[RawBlock], right: Sequence[RawBlock], wide: Sequence[RawBlock] = ()
) -> bool:
    """Is this page set in two columns?

    Three tests, all needed:

    1. Each side of the middle holds a column: at least two blocks, or one block of 200
       characters or more (PyMuPDF often returns a whole column of references as a single
       block). One short thing on the right, such as a page number, is not a column.
    2. The two sides run beside each other: the height they SHARE is more than half the height
       of the shorter side. A page with one column has things on the right too (a date, a page
       number), but those do not run down the page beside the text.
    3. The wide blocks hold less than half of the page's characters. On a one-column page with
       formulas, the numbers "(1)", "(2)" at the right edge and the short formulas left of
       them pass tests 1 and 2, yet nearly all the text is in full-width paragraphs.
    """

    def is_column(side: Sequence[RawBlock]) -> bool:
        return len(side) >= 2 or sum(len(b.text) for b in side) >= COLUMN_MIN_CHARS

    if not is_column(left) or not is_column(right):
        return False
    left_top, left_bottom = min(b.y0 for b in left), max(b.y1 for b in left)
    right_top, right_bottom = min(b.y0 for b in right), max(b.y1 for b in right)
    shared = min(left_bottom, right_bottom) - max(left_top, right_top)
    shorter = min(left_bottom - left_top, right_bottom - right_top)
    if shorter <= 0 or shared <= 0.5 * shorter:
        return False
    in_wide = sum(len(b.text) for b in wide)
    in_all = in_wide + sum(len(b.text) for b in [*left, *right])
    return in_wide < 0.5 * in_all


def reading_order(blocks: Sequence[RawBlock], page_width: float) -> list[RawBlock]:
    """The blocks in the order a person reads them.

    One column: top to bottom. Two columns: every wide block cuts the page into a band above
    it and a band below it; inside a band the whole left column is read before the right one.
    """
    left, right, wide = split_columns(blocks, page_width)
    if not is_two_column(left, right, wide):
        return _rows_then_left_to_right(blocks)

    wide = sorted(wide, key=lambda b: (b.y0, b.x0))

    def band_of(block: RawBlock) -> int:
        # Band 0 is above the first wide block, band 1 between the first and the second, ...
        return sum(1 for w in wide if w.y0 <= block.y0)

    ordered: list[RawBlock] = []
    for band in range(len(wide) + 1):
        ordered.extend(sorted((b for b in left if band_of(b) == band), key=lambda b: b.y0))
        ordered.extend(sorted((b for b in right if band_of(b) == band), key=lambda b: b.y0))
        if band < len(wide):
            ordered.append(wide[band])
    return ordered


def body_font_size(blocks: Sequence[RawBlock]) -> float:
    """The font size that carries the most characters: the size of ordinary paragraphs.

    Counted in characters, not in blocks: a paper has many short headings and captions but
    most of its letters are body text. Returns 0.0 when no size is known.
    """
    weight: Counter[float] = Counter()
    for block in blocks:
        if block.font_size > 0:
            weight[round(block.font_size, 1)] += len(block.text)
    if not weight:
        return 0.0
    # Among equally common sizes take the smaller one, so the result does not depend on order.
    return max(sorted(weight), key=lambda size: weight[size])


def heading_level(block: RawBlock, body_size: float) -> int | None:
    """1, 2 or 3 when the block looks like a heading, else None.

    Level 1: at least 1.5 times the body size. Level 2: at least 1.15 times. Level 3: at least 0.85 of
    the body size and every character bold. Only short blocks qualify. A heading set in body size and not in
    bold (small capitals, italics) is NOT found: see INGEST-LIMITS.md.
    """
    if body_size <= 0 or block.font_size <= 0:
        return None
    if len(block.text) > HEADING_MAX_CHARS or block.n_lines > HEADING_MAX_LINES:
        return None
    if not _WORD.search(block.text):
        # No word of three letters: a big page number, a formula, or a label inside a figure
        # ("A", "tM", "P(x,t)"). Figures often use large type; they are not headings.
        return None
    ratio = block.font_size / body_size
    if ratio >= HEADING_1_FACTOR:
        return 1
    if ratio >= HEADING_2_FACTOR:
        return 2
    # 0.85: physics journals set bold section headings in 9 point over a 10 point body.
    if block.bold and ratio >= BOLD_HEADING_FACTOR:
        return 3
    return None


def group_lines(lines: Sequence[RawBlock]) -> list[list[RawBlock]]:
    """Put single lines (from OCR) together into paragraphs.

    A line joins a paragraph when it starts less than 0.7 of a line height below that
    paragraph's last line AND the two overlap sideways. Several paragraphs stay open at once,
    so the lines of two columns, which arrive mixed when sorted from the top, are not glued
    across the gap between the columns.
    """
    groups: list[list[RawBlock]] = []
    for line in sorted(lines, key=lambda b: (b.y0, b.x0)):
        home = None
        for group in groups:
            last = group[-1]
            gap = line.y0 - last.y1
            overlap = min(line.x1, last.x1) - max(line.x0, last.x0)
            if overlap > 0 and -0.5 * (last.y1 - last.y0) <= gap <= 0.7 * (last.y1 - last.y0):
                home = group
                break
        if home is None:
            groups.append([line])
        else:
            home.append(line)
    return groups


_LAST_WORD = re.compile(r"([^\W\d_]+)-$")
_FIRST_WORD = re.compile(r"^([^\W\d_]+)")
_ANY_WORD = re.compile(r"[^\W\d_]+")


def words_of(lines: Iterable[str]) -> set[str]:
    """Every word of the given lines, lower-cased. Used as "the words this document spells"."""
    return {word.lower() for line in lines for word in _ANY_WORD.findall(line)}


def join_lines(lines: Sequence[str], known_words: Set[str] = frozenset()) -> str:
    """The lines of one paragraph as one line of text.

    Lines are joined by a space. The hard case is a line that ends in a hyphen and is followed
    by a line that starts with a small letter. The hyphen may be part of the word
    ("high-" + "entropy") or put there by the typesetter to break a word ("effi-" + "cient").
    The page alone cannot tell. So the document is asked:

    - if the two halves glued together ("efficient") are a word the document spells somewhere
      else (`known_words`), the hyphen is the typesetter's and is removed;
    - otherwise the hyphen STAYS and the halves are joined around it: "high-entropy" is right,
      and a broken word seen only once stays "sinter-ing".

    So a word is never invented: every joined word is one the document itself contains.
    """
    out = ""
    for line in lines:
        line = " ".join(line.split())
        if not line:
            continue
        if not out:
            out = line
        elif out.endswith("-") and line[0].islower():
            head, tail = _LAST_WORD.search(out), _FIRST_WORD.match(line)
            if head and tail and (head.group(1) + tail.group(1)).lower() in known_words:
                out = out[:-1] + line
            else:
                out += line
        else:
            out += " " + line
    return out


def split_side_by_side(lines: Sequence[RawBlock], page_width: float) -> list[list[RawBlock]]:
    """Cut one block's lines in two when the block runs across both columns of a page.

    The block is cut only when ALL of this holds: some of its lines end left of the middle of
    the page, the others start right of it, none crosses the middle, and the two groups are
    more than `SIDE_BY_SIDE_GAP` apart. The left lines come first; inside each piece the order
    of the lines is kept.

    Why so narrow: the first version cut at any sideways gap of 8 points. On real papers that
    also cut "II." from "COMPUTATIONAL METHODS" in a heading and the pieces of formulas from
    each other. The gap between two columns always holds the middle of the page; the gap after
    a heading number almost never does. A page with three columns is not handled.

    The whole story: `docs/prooflayer/DEBUGGING-NOTES.md`, entry 5.
    """
    middle = page_width / 2
    left = [line for line in lines if line.x1 <= middle]
    right = [line for line in lines if line.x0 >= middle]
    if not left or not right or len(left) + len(right) != len(lines):
        return [list(lines)] if lines else []
    if min(line.x0 for line in right) - max(line.x1 for line in left) < SIDE_BY_SIDE_GAP:
        return [list(lines)]
    return [left, right]
