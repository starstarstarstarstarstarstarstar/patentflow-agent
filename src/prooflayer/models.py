"""The ProofLayer data model: what a document is, what a chunk is, what an answer is.

Read `docs/prooflayer/SPEC.md` section 4 first; it has the picture. The one idea to keep in mind:

    THE TEXT OF A PAGE (`Page.text`) IS THE ONLY RULER.

Every position in this file is a pair of character offsets into the text of one page. A block is
a slice of its page. A chunk is one or more slices (`SourceSpan`). The quote behind a claim is
one or more slices. So any citation can be checked by a machine: open the page, cut the text at
the two offsets, compare. Nothing is "about here"; it is either exactly there or the check fails.

Two more rules that hold everywhere below:

- The models refuse wrong data when they are BUILT, not later. A chunk whose offsets do not add
  up to its text, or an answer that claims support its claims do not have, raises an error on
  construction. Code that receives one of these objects does not have to check again.
- The models cannot be changed after they are built (`frozen=True`). To change a claim you make a
  new claim (`claim.with_verdict(...)` or `claim.model_copy(update={...})`). Pydantic has a quiet
  door here: assigning to a field, and `model_copy(update=...)`, do not run the checks again, so
  a model could be edited into a state its own rules forbid. `frozen=True` shuts the first, and
  `Model.model_copy` below shuts the second (`docs/prooflayer/DEBUGGING-NOTES.md`, entry 1).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from prooflayer.ids import stable_id

# Bump when a stored document or answer written by an older version can no longer be read.
SCHEMA_VERSION = 1

# What sits between two blocks in the text of a page, and between two spans in the text of a
# chunk. They are named constants because offsets are counted across them: a parser and a
# chunker that disagreed about one character here would shift every citation after it.
BLOCK_JOIN = "\n\n"
SPAN_JOIN = "\n"

# Values allowed in the free-form `metadata` / `attributes` dictionaries. Only plain JSON values,
# so a model always survives a trip to JSON and back unchanged.
JsonScalar = str | int | float | bool | None


def utcnow() -> datetime:
    return datetime.now(UTC)


class Model(BaseModel):
    """Base for every ProofLayer model: unknown fields are an error, instances are read-only."""

    # extra="forbid": a misspelt field name (`char_strat=`) fails at once instead of being
    # dropped without a word.
    model_config = ConfigDict(extra="forbid", frozen=True)

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        """A copy, optionally with some fields replaced, with every rule checked again.

        Pydantic's own `model_copy(update=...)` writes the new values in WITHOUT validating them.
        Here a copy that was changed is rebuilt from its plain data, so it passes through the
        same checks as a model built by hand.
        """
        copied = super().model_copy(update=update, deep=deep)
        if not update:
            return copied
        return type(self).model_validate(copied.model_dump(warnings=False))


# ------------------------------------------------------------------------------- geometry


class BoundingBox(Model):
    """A rectangle on a page, in PDF points (1 point = 1/72 inch).

    The origin is the TOP-LEFT corner of the page and y grows downward (the convention of
    PyMuPDF, the PDF library chosen in CONTRACT decision D3). For OCR output on an image the same
    shape is used with pixels as the unit; `OcrLine` says so.
    """

    x0: float
    y0: float
    x1: float
    y1: float

    @model_validator(mode="after")
    def _corners_in_order(self) -> Self:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError("a box needs x0 <= x1 and y0 <= y1 (top-left corner first)")
        return self

    @staticmethod
    def around(boxes: Iterable[BoundingBox]) -> BoundingBox | None:
        """The smallest box that contains all the given boxes, or None when there are none."""
        boxes = list(boxes)
        if not boxes:
            return None
        return BoundingBox(
            x0=min(b.x0 for b in boxes),
            y0=min(b.y0 for b in boxes),
            x1=max(b.x1 for b in boxes),
            y1=max(b.y1 for b in boxes),
        )


# ------------------------------------------------------------------------------- documents


class BlockKind(str, Enum):
    text = "text"
    heading = "heading"
    table = "table"
    figure = "figure"
    other = "other"


class TextSource(str, Enum):
    """Where the characters came from. OCR text can contain misread characters; text stored in
    the file cannot. A citation into OCR text should be shown with that warning."""

    native = "native"
    ocr = "ocr"


class Block(Model):
    """One piece of a page in reading order: a paragraph, a heading, the text of a table.

    `text` is exactly `page.text[char_start:char_end]`; `Page` checks that.
    `bbox` is None for a source that has no layout (plain text, patent XML).
    """

    block_id: str = Field(min_length=1)
    page_number: int = Field(ge=1)
    order: int = Field(ge=0, description="Position in reading order on the page, from 0")
    kind: BlockKind = BlockKind.text
    text: str
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    bbox: BoundingBox | None = None
    source: TextSource = TextSource.native
    confidence: float | None = Field(
        None, ge=0.0, le=1.0, description="OCR confidence; None for native text"
    )
    heading_level: int | None = Field(None, ge=1, le=6)
    section: str | None = Field(
        None, description="A section name given by the source itself, such as 'claims'"
    )
    table_id: str | None = None

    @model_validator(mode="after")
    def _offsets_match_text(self) -> Self:
        if self.char_end - self.char_start != len(self.text):
            raise ValueError(
                f"block {self.block_id}: offsets {self.char_start}..{self.char_end} span "
                f"{self.char_end - self.char_start} characters but the text has {len(self.text)}"
            )
        return self


class BlockDraft(Model):
    """A block before its offsets are known. `page_from_blocks` turns drafts into blocks."""

    text: str = Field(min_length=1)
    kind: BlockKind = BlockKind.text
    bbox: BoundingBox | None = None
    source: TextSource = TextSource.native
    confidence: float | None = Field(None, ge=0.0, le=1.0)
    heading_level: int | None = Field(None, ge=1, le=6)
    section: str | None = None
    table_id: str | None = None


class TableCell(Model):
    """One cell of a table. Rows and columns count from 0. The box is the cell's own box."""

    row: int = Field(ge=0)
    col: int = Field(ge=0)
    text: str = ""
    bbox: BoundingBox | None = None


class Table(Model):
    """A table found on a page, kept as cells so that a value keeps its row and its column.

    `block_id` names the block of the page that holds the table written out as text. That is
    how a table gets character offsets and can be cited like any other text.
    """

    table_id: str = Field(min_length=1)
    page_number: int = Field(ge=1)
    n_rows: int = Field(ge=1)
    n_cols: int = Field(ge=1)
    cells: list[TableCell] = Field(default_factory=list)
    header_rows: int = Field(0, ge=0, description="How many of the first rows are header rows")
    bbox: BoundingBox | None = None
    caption: str | None = None
    block_id: str | None = None

    @model_validator(mode="after")
    def _cells_fit(self) -> Self:
        if self.header_rows > self.n_rows:
            raise ValueError(f"table {self.table_id}: more header rows than rows")
        seen: set[tuple[int, int]] = set()
        for cell in self.cells:
            where = (cell.row, cell.col)
            if cell.row >= self.n_rows or cell.col >= self.n_cols:
                raise ValueError(f"table {self.table_id}: cell {where} is outside the table")
            if where in seen:
                raise ValueError(f"table {self.table_id}: cell {where} is given twice")
            seen.add(where)
        return self

    def rows(self) -> list[list[str]]:
        """The table as a list of rows of cell text. A cell nobody filled is an empty string."""
        grid = [["" for _ in range(self.n_cols)] for _ in range(self.n_rows)]
        for cell in self.cells:
            grid[cell.row][cell.col] = cell.text
        return grid


class Page(Model):
    """One page: its text, and the blocks and tables found in that text.

    A source without pages (plain text, XML) is stored as ONE page with no width and height.
    """

    page_number: int = Field(ge=1)
    text: str
    blocks: list[Block] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    width: float | None = Field(None, gt=0)
    height: float | None = Field(None, gt=0)

    @model_validator(mode="after")
    def _blocks_are_slices_of_the_text(self) -> Self:
        previous_end = 0
        for position, block in enumerate(self.blocks):
            name = f"page {self.page_number}, block {block.block_id}"
            if block.page_number != self.page_number:
                raise ValueError(f"{name}: says it is on page {block.page_number}")
            if block.order != position:
                raise ValueError(f"{name}: order {block.order} but it is at position {position}")
            if block.char_start < previous_end:
                raise ValueError(f"{name}: starts before the block in front of it ends")
            if self.text[block.char_start : block.char_end] != block.text:
                raise ValueError(f"{name}: its text is not what the page has at its offsets")
            previous_end = block.char_end
        block_ids = {b.block_id for b in self.blocks}
        for table in self.tables:
            if table.page_number != self.page_number:
                raise ValueError(f"table {table.table_id}: says it is on page {table.page_number}")
            if table.block_id is not None and table.block_id not in block_ids:
                raise ValueError(f"table {table.table_id}: block {table.block_id} is not here")
        return self


def page_from_blocks(
    document_id: str,
    page_number: int,
    drafts: Sequence[BlockDraft],
    *,
    tables: Sequence[Table] = (),
    width: float | None = None,
    height: float | None = None,
) -> Page:
    """Build a page from blocks in reading order, working out the text and every offset.

    Every parser needs this arithmetic, and getting it wrong by one character breaks every
    citation on the page. So it is written once, here, and the parsers call it.
    The page text is the block texts joined by `BLOCK_JOIN`.
    """
    blocks: list[Block] = []
    cursor = 0
    for order, draft in enumerate(drafts):
        if order:
            cursor += len(BLOCK_JOIN)
        blocks.append(
            Block(
                block_id=stable_id("blk", document_id, page_number, order),
                page_number=page_number,
                order=order,
                char_start=cursor,
                char_end=cursor + len(draft.text),
                **draft.model_dump(),
            )
        )
        cursor += len(draft.text)
    return Page(
        page_number=page_number,
        text=BLOCK_JOIN.join(d.text for d in drafts),
        blocks=blocks,
        tables=list(tables),
        width=width,
        height=height,
    )


class Document(Model):
    """A parsed document. Everything later (chunks, evidence, answers) points back into it."""

    schema_version: Literal[1] = SCHEMA_VERSION
    document_id: str = Field(min_length=1)
    collection: str = Field(
        "default",
        min_length=1,
        description="A named set of documents that is searched together",
    )
    title: str = ""
    source_name: str = Field(min_length=1, description="A file name or label, not a full path")
    media_type: str = Field(min_length=1, description="For example application/pdf")
    sha256: str = Field(description="Checksum of the original bytes, 64 hexadecimal characters")
    parser: str = Field(min_length=1, description="Name and version of what parsed it")
    pages: list[Page] = Field(min_length=1)
    metadata: dict[str, JsonScalar] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _pages_and_ids_are_consistent(self) -> Self:
        if len(self.sha256) != 64 or any(c not in "0123456789abcdef" for c in self.sha256):
            raise ValueError("sha256 must be 64 lower-case hexadecimal characters")
        numbers = [p.page_number for p in self.pages]
        if numbers != list(range(1, len(numbers) + 1)):
            raise ValueError(f"pages must be numbered 1, 2, 3, ... in order; got {numbers}")
        for what, ids in (
            ("block", [b.block_id for p in self.pages for b in p.blocks]),
            ("table", [t.table_id for p in self.pages for t in p.tables]),
        ):
            if len(ids) != len(set(ids)):
                raise ValueError(f"two {what}s in document {self.document_id} share an id")
        return self

    def page(self, page_number: int) -> Page:
        if not 1 <= page_number <= len(self.pages):
            raise KeyError(f"document {self.document_id} has no page {page_number}")
        return self.pages[page_number - 1]

    def span_text(self, span: SourceSpan) -> str:
        """The text a span points at. Raises if the span does not lie inside this document."""
        if span.document_id != self.document_id:
            raise ValueError(f"span is in document {span.document_id}, not {self.document_id}")
        text = self.page(span.page_number).text
        if span.char_end > len(text):
            raise ValueError(
                f"span {span.char_start}..{span.char_end} runs past the end of page "
                f"{span.page_number} ({len(text)} characters)"
            )
        return text[span.char_start : span.char_end]

    def summary(self) -> DocumentSummary:
        return DocumentSummary(
            document_id=self.document_id,
            collection=self.collection,
            title=self.title,
            source_name=self.source_name,
            media_type=self.media_type,
            sha256=self.sha256,
            page_count=len(self.pages),
            created_at=self.created_at,
        )


class DocumentSummary(Model):
    """What a list of documents shows: the facts about a document without its pages."""

    document_id: str
    collection: str
    title: str
    source_name: str
    media_type: str
    sha256: str
    page_count: int = Field(ge=1)
    created_at: datetime


# ------------------------------------------------------------------------------- chunks


class SourceSpan(Model):
    """A stretch of text in a document: page number and two character offsets into `Page.text`.

    `char_end` is one past the last character, as in a Python slice: `text[char_start:char_end]`.
    `bbox`, when present, is a box that CONTAINS the text. It need not be tight: a span cut out
    of a paragraph may carry the paragraph's box.
    """

    document_id: str = Field(min_length=1)
    page_number: int = Field(ge=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=1)
    bbox: BoundingBox | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> Self:
        if self.char_end <= self.char_start:
            raise ValueError("a span must hold at least one character (char_end > char_start)")
        return self

    def __len__(self) -> int:
        return self.char_end - self.char_start


class ChunkKind(str, Enum):
    text = "text"
    table = "table"


class Chunk(Model):
    """A piece of a document sized for search and for a model's context window.

    `text` is the text at the spans, in order, joined by `SPAN_JOIN`. Usually there is one span.
    There are several when a chunk crosses a page break, or when a table chunk repeats the
    header row in front of its own rows.
    """

    chunk_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    ordinal: int = Field(ge=0, description="Position of the chunk in its document, from 0")
    kind: ChunkKind = ChunkKind.text
    text: str = Field(min_length=1)
    spans: list[SourceSpan] = Field(min_length=1)
    heading_path: list[str] = Field(
        default_factory=list, description="Headings above the chunk, outermost first"
    )
    table_id: str | None = None
    chunker: str = Field(min_length=1, description="Name and version of what made the chunk")
    metadata: dict[str, JsonScalar] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _spans_add_up_to_the_text(self) -> Self:
        for span in self.spans:
            if span.document_id != self.document_id:
                raise ValueError(f"chunk {self.chunk_id}: a span points into another document")
        expected = sum(len(s) for s in self.spans) + len(SPAN_JOIN) * (len(self.spans) - 1)
        if expected != len(self.text):
            raise ValueError(
                f"chunk {self.chunk_id}: the spans cover {expected} characters (joins included) "
                f"but the text has {len(self.text)}"
            )
        return self

    def locate(self, start: int, end: int) -> list[SourceSpan]:
        """Turn a slice of this chunk's text, `text[start:end]`, into spans on the page.

        This is how a quote found inside a chunk gets its exact place in the document. A quote
        that runs across the join between two spans comes back as two spans. The join characters
        themselves are not in the document, so they belong to no span.
        """
        if not 0 <= start < end <= len(self.text):
            raise ValueError(
                f"chunk {self.chunk_id}: slice {start}..{end} is not inside a text of "
                f"{len(self.text)} characters"
            )
        found: list[SourceSpan] = []
        cursor = 0  # where the current span begins inside the chunk text
        for span in self.spans:
            overlap_start = max(start, cursor)
            overlap_end = min(end, cursor + len(span))
            if overlap_start < overlap_end:
                found.append(
                    SourceSpan(
                        document_id=span.document_id,
                        page_number=span.page_number,
                        char_start=span.char_start + (overlap_start - cursor),
                        char_end=span.char_start + (overlap_end - cursor),
                        bbox=span.bbox,
                    )
                )
            cursor += len(span) + len(SPAN_JOIN)
        if not found:
            raise ValueError(f"chunk {self.chunk_id}: slice {start}..{end} holds only a join")
        return found


def chunk_problems(chunk: Chunk, document: Document) -> list[str]:
    """Everything wrong with a chunk when it is held against its document. Empty list = sound.

    A chunk checks its own arithmetic when it is built, but it cannot see the document. This
    function does the part that needs the document: is the text really what the pages say?
    """
    try:
        from_pages = SPAN_JOIN.join(document.span_text(span) for span in chunk.spans)
    except (KeyError, ValueError) as error:
        return [f"chunk {chunk.chunk_id}: {error}"]
    if from_pages != chunk.text:
        return [f"chunk {chunk.chunk_id}: its text is not the text at its spans"]
    return []


# ------------------------------------------------------------------------------- retrieval


class SearchFilter(Model):
    """Which chunks a search may return. None means "no limit of that kind"."""

    collection: str | None = None
    document_ids: list[str] | None = None


class RetrievalQuery(Model):
    text: str = Field(min_length=1)
    top_k: int = Field(10, ge=1, le=200)
    where: SearchFilter = Field(default_factory=SearchFilter)


class IndexHit(Model):
    """What an index returns: which chunk, and that index's own score (higher is better)."""

    chunk_id: str
    score: float


class RetrievedChunk(Model):
    """A chunk a retriever found, with the retriever's name beside the score.

    Scores of different retrievers are on different scales (BM25, cosine similarity, a fused
    rank score), so a score is never shown or compared without `retriever`.
    """

    chunk: Chunk
    score: float
    rank: int = Field(ge=1)
    retriever: str = Field(min_length=1)
    component_scores: dict[str, float] = Field(default_factory=dict)


class OcrLine(Model):
    """One line of text read from an image. The box is in PIXELS of that image."""

    text: str
    bbox: BoundingBox
    confidence: float = Field(ge=0.0, le=1.0)


# ------------------------------------------------------------------------------- answers


class SupportStatus(str, Enum):
    """How well the cited source backs a statement.

    The first four values are the ones PatentFlow's checker and the EvalBench labels already use,
    spelt the same, so nothing has to be translated. `unverified` is new: it is what a claim is
    before any checker has looked at it. It exists so that "nobody checked" can never be
    mistaken for "checked and fine".
    """

    supported = "supported"
    partial = "partial"
    unsupported = "unsupported"
    invalid_citation = "invalid_citation"
    unverified = "unverified"


# From worst to best. An answer is only as good as its weakest claim.
_SUPPORT_ORDER = (
    SupportStatus.invalid_citation,
    SupportStatus.unsupported,
    SupportStatus.unverified,
    SupportStatus.partial,
    SupportStatus.supported,
)


def weakest_support(statuses: Iterable[SupportStatus]) -> SupportStatus:
    """The worst status in a group. An empty group has shown nothing, so it is `unsupported`."""
    statuses = list(statuses)
    if not statuses:
        return SupportStatus.unsupported
    return min(statuses, key=_SUPPORT_ORDER.index)


class CheckResult(Model):
    """One named check a verifier ran on a claim, and whether it passed."""

    name: str = Field(min_length=1)
    passed: bool
    detail: str = ""


class Evidence(Model):
    """A quote offered in support of a claim, and where it sits in the document.

    `spans` is empty when the quote was NOT found in the source. Such evidence is kept (it shows
    what the model made up) but it can never make a claim supported.
    """

    chunk_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    spans: list[SourceSpan] = Field(default_factory=list)

    @model_validator(mode="after")
    def _spans_are_in_the_named_document(self) -> Self:
        if any(s.document_id != self.document_id for s in self.spans):
            raise ValueError("evidence: a span points into a different document than the quote")
        return self

    @property
    def located(self) -> bool:
        return bool(self.spans)


class Claim(Model):
    """One checkable statement with the quotes offered for it and the verdict on them."""

    claim_id: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    evidence: list[Evidence] = Field(default_factory=list)
    support: SupportStatus = SupportStatus.unverified
    checks: list[CheckResult] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    verifier: str | None = Field(
        None, description="Name and version of what set `support`, for example rules/4"
    )
    attributes: dict[str, JsonScalar] = Field(
        default_factory=dict, description="Fields an application adds, such as value and unit"
    )

    @model_validator(mode="after")
    def _a_verdict_needs_grounds(self) -> Self:
        checked = self.support is not SupportStatus.unverified
        if checked and not self.verifier:
            raise ValueError(
                f"claim {self.claim_id}: a verdict must name the verifier that gave it"
            )
        if not checked and self.verifier:
            raise ValueError(f"claim {self.claim_id}: it names a verifier but has no verdict")
        if self.support in (SupportStatus.supported, SupportStatus.partial) and not any(
            e.located for e in self.evidence
        ):
            raise ValueError(
                f"claim {self.claim_id}: '{self.support.value}' needs at least one quote that "
                "was found in the source"
            )
        return self

    def with_verdict(
        self,
        support: SupportStatus,
        *,
        verifier: str,
        checks: Sequence[CheckResult] = (),
        warnings: Sequence[str] = (),
        evidence: Sequence[Evidence] | None = None,
    ) -> Claim:
        """A new claim carrying a verifier's verdict. The rules above are checked again."""
        return Claim(
            claim_id=self.claim_id,
            statement=self.statement,
            evidence=list(self.evidence if evidence is None else evidence),
            support=support,
            checks=list(checks),
            warnings=[*self.warnings, *warnings],
            verifier=verifier,
            attributes=dict(self.attributes),
        )


class AbstainReason(str, Enum):
    no_evidence = "no_evidence"  # retrieval found nothing usable
    insufficient_support = "insufficient_support"  # claims were made but none survived checking
    out_of_scope = "out_of_scope"  # the documents are not about the question
    model_error = "model_error"  # the model failed or returned something unreadable


class Usage(Model):
    """What producing an answer cost in model work. Money is not here on purpose: a local model
    has no API charge, and its real cost (electricity, hardware) is not measured."""

    model: str | None = None
    model_calls: int = Field(0, ge=0)
    prompt_tokens: int = Field(0, ge=0)
    completion_tokens: int = Field(0, ge=0)
    latency_s: float = Field(0.0, ge=0.0)


class Answer(Model):
    """The answer to one question: either claims with their verdicts, or a refusal with a reason.

    Rules enforced on construction:
    - An answer that abstains has no text and no claims, says why, and is `unsupported`.
    - An answer that does not abstain has at least one claim, and its `support` is the WORST
      status among its claims. An answer cannot look better than its weakest claim.
    - `dropped` holds claims that were produced but withheld from the text. Each keeps its
      status and its checks, which is the record of why it was dropped.
    Use `Answer.from_claims(...)` and `Answer.abstain(...)`; they fill `support` correctly.
    """

    schema_version: Literal[1] = SCHEMA_VERSION
    answer_id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    text: str = ""
    claims: list[Claim] = Field(default_factory=list)
    dropped: list[Claim] = Field(default_factory=list)
    support: SupportStatus
    abstained: bool = False
    abstain_reason: AbstainReason | None = None
    abstain_detail: str = ""
    retrieved: list[RetrievedChunk] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    usage: Usage | None = None
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _status_tells_the_truth(self) -> Self:
        if self.abstained:
            if self.abstain_reason is None:
                raise ValueError("an answer that abstains must give a reason")
            if self.claims or self.text:
                raise ValueError("an answer that abstains carries no text and no claims")
            if self.support is not SupportStatus.unsupported:
                raise ValueError("an answer that abstains has support 'unsupported'")
            return self
        if self.abstain_reason is not None:
            raise ValueError("abstain_reason is set but abstained is False")
        if not self.claims:
            raise ValueError(
                "an answer that does not abstain needs at least one claim: text with no claim "
                "behind it is exactly what this engine must not hand out"
            )
        worst = weakest_support(c.support for c in self.claims)
        if self.support is not worst:
            raise ValueError(
                f"answer support is '{self.support.value}' but its weakest claim is '{worst.value}'"
            )
        return self

    @classmethod
    def from_claims(
        cls, *, answer_id: str, question: str, text: str, claims: Sequence[Claim], **more: object
    ) -> Answer:
        return cls(
            answer_id=answer_id,
            question=question,
            text=text,
            claims=list(claims),
            support=weakest_support(c.support for c in claims),
            **more,
        )

    @classmethod
    def abstain(
        cls,
        *,
        answer_id: str,
        question: str,
        reason: AbstainReason,
        detail: str = "",
        **more: object,
    ) -> Answer:
        return cls(
            answer_id=answer_id,
            question=question,
            support=SupportStatus.unsupported,
            abstained=True,
            abstain_reason=reason,
            abstain_detail=detail,
            **more,
        )
