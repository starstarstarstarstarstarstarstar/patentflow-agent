"""What the API takes in and gives out, as typed models.

Where the engine already has a model for a thing (a block, a table, a chunk's spans, an answer
with its claims and evidence) the API returns THAT model unchanged, so a position means the same
in a response as it does inside the engine: a page number and two character offsets into the
page's text. The models here are only the ones the engine does not have: requests, lists with
paging, and the status of an ingest.

Request models refuse fields they do not know (`extra="forbid"`): a misspelt field name is an
error the caller sees, not a setting that is silently ignored.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Annotated, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from prooflayer.api.settings import (
    ASK_MAX_TOP_K,
    QUERY_MAX_CHARS,
    SEARCH_MAX_OFFSET,
    SEARCH_MAX_TOP_K,
)
from prooflayer.models import (
    Answer,
    Block,
    ChunkKind,
    DocumentSummary,
    JsonScalar,
    SourceSpan,
    Table,
)

T = TypeVar("T")

# A collection name is used in ids and in filters, so it is kept to plain characters.
# `pattern` is a regular expression: a letter or digit first, then up to 63 more characters.
CollectionName = Annotated[
    str,
    Field(
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$",
        description="A named set of documents that is searched together",
        examples=["default"],
    ),
]
DocumentIds = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=64)]],
    Field(min_length=1, max_length=100, description="Only look inside these documents"),
]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Paginated(BaseModel, Generic[T]):
    """One page of a list. Ask for the next page with `offset = offset + limit`."""

    items: list[T]
    total: int = Field(description="How many items there are in all, on every page together")
    limit: int = Field(description="The page size that was asked for")
    offset: int = Field(description="How many items were skipped before this page")


# ------------------------------------------------------------------------------- ingest


class IngestStage(str, Enum):
    """Where an ingest is. `done` and `failed` are final."""

    queued = "queued"
    parsing = "parsing"
    chunking = "chunking"
    saving = "saving"
    embedding = "embedding"
    done = "done"
    failed = "failed"


class IngestStatus(BaseModel):
    """The record of one ingest: one file being turned into a searchable document."""

    ingest_id: str = Field(examples=["ing_5f0c2a9d3b7e4a11"])
    status: IngestStage
    document_id: str = Field(
        description="Made from the collection and the checksum of the bytes, so it is known "
        "before parsing starts and the same file always gets the same id"
    )
    collection: str
    source_name: str = Field(description="The file name that was given; a label, never a path")
    media_type: str = Field(description="Decided from the first bytes of the file, not its name")
    size_bytes: int
    sha256: str
    pages: int | None = Field(None, description="Known once parsing has finished")
    chunks: int | None = Field(None, description="Known once chunking has finished")
    vectors: int | None = Field(None, description="Chunks that got an embedding vector")
    warnings: list[str] = Field(default_factory=list)
    error: str | None = Field(None, description="Why it failed; only when `status` is `failed`")
    created_at: datetime
    finished_at: datetime | None = None


class RegisterRequest(Request):
    """A file that is already on the server, named by its path below the register folder."""

    path: str = Field(
        min_length=1,
        max_length=1024,
        description="Relative to the server's register folder; it may not leave that folder",
        examples=["papers/attention.pdf"],
    )
    collection: CollectionName = "default"
    title: str | None = Field(None, max_length=300)
    wait: bool = Field(False, description="Answer only when the ingest has finished")


# ---------------------------------------------------------------------------- documents


class PageInfo(BaseModel):
    page_number: int
    chars: int = Field(description="Length of the page's text, in characters")
    blocks: int
    tables: int
    width: float | None = None
    height: float | None = None


class DocumentDetail(BaseModel):
    """A document without its text: the facts about it and a line per page."""

    document: DocumentSummary
    parser: str = Field(description="Name and version of what parsed it", examples=["pymupdf/1"])
    metadata: dict[str, JsonScalar]
    chunk_count: int
    pages: list[PageInfo]


class PageBlocks(BaseModel):
    """One page: its blocks in reading order (paged), and its tables as cells.

    A block's `char_start` and `char_end` are offsets into the page's text. Ask for the text
    itself with `include_text=true`.
    """

    document_id: str
    page_number: int
    width: float | None = None
    height: float | None = None
    chars: int
    total: int = Field(description="Blocks on the page in all")
    limit: int
    offset: int
    items: list[Block]
    tables: list[Table]
    text: str | None = Field(None, description="The page's whole text; only when asked for")


# ------------------------------------------------------------------------------- search


class SearchMode(str, Enum):
    """`keyword` ranks by the words in common (BM25 on SQLite, `ts_rank` on PostgreSQL).
    `vector` ranks by closeness of meaning (an embedding model). `hybrid` runs both and merges
    the two lists by rank."""

    keyword = "keyword"
    vector = "vector"
    hybrid = "hybrid"


class SearchRequest(Request):
    query: str = Field(min_length=1, max_length=QUERY_MAX_CHARS, examples=["sintering temperature"])
    mode: SearchMode = SearchMode.hybrid
    rerank: bool = Field(
        False,
        description="Put the found chunks in a new order with the cross-encoder model. "
        "Off by default; slower; an error 503 when that model is not installed",
    )
    top_k: int = Field(10, ge=1, le=SEARCH_MAX_TOP_K, description="How many hits to return")
    offset: int = Field(0, ge=0, le=SEARCH_MAX_OFFSET, description="Hits to skip (paging)")
    collection: CollectionName | None = None
    document_ids: DocumentIds | None = None


class SearchHit(BaseModel):
    """A chunk that was found. A score only means something beside `retriever`: BM25, cosine
    similarity and a merged rank score are on different scales."""

    rank: int = Field(description="1 is the best hit of the whole search, not of this page")
    score: float
    retriever: str
    component_scores: dict[str, float] = Field(
        description="For a hybrid search: the score each retriever gave on its own"
    )
    chunk_id: str
    document_id: str
    ordinal: int = Field(description="Position of the chunk in its document, from 0")
    kind: ChunkKind
    heading_path: list[str]
    text: str
    spans: list[SourceSpan] = Field(description="Where the text sits in the document")


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    retriever: str = Field(description="Name of the retriever that ran", examples=["hybrid"])
    reranked: bool
    limit: int
    offset: int
    has_more: bool = Field(description="True when at least one more hit follows this page")
    items: list[SearchHit]


# ---------------------------------------------------------------------------------- ask


class Workflow(str, Enum):
    """`pipeline`: retrieve once, one model call, check every claim. `agent`: plan extra
    queries, and when a claim fails checking, rewrite the query and read further passages
    (slower, more model calls; see `docs/prooflayer/AGENT.md`)."""

    pipeline = "pipeline"
    agent = "agent"


class AskRequest(Request):
    question: str = Field(
        min_length=1,
        max_length=QUERY_MAX_CHARS,
        examples=["At what temperature are the pellets sintered?"],
    )
    workflow: Workflow = Workflow.pipeline
    search_mode: SearchMode = SearchMode.hybrid
    top_k: int = Field(8, ge=1, le=ASK_MAX_TOP_K, description="Passages shown to the model")
    collection: CollectionName | None = None
    document_ids: DocumentIds | None = None
    keep_partial: bool = Field(
        True, description="Keep claims judged `partial` in the answer (marked), or drop them"
    )
    max_extra_rounds: int = Field(
        2, ge=0, le=2, description="Agent only: how many times it may search again"
    )
    include_retrieved: bool = Field(
        False, description="Also return every passage that was shown to the model"
    )


class AnswerEnvelope(BaseModel):
    """An answer as the engine made it.

    `answer.claims` are the statements that passed checking, each with its `evidence` (the
    quote and where it sits) and the `checks` that were run. `answer.dropped` are statements
    the model made that did NOT pass; they are kept so that it can be seen what was withheld
    and why. When `answer.abstained` is true there is no text: `abstain_reason` says why.
    """

    answer: Answer
    trace_available: bool = Field(
        description="True for an answer made by the agent: its trace can be fetched"
    )


class AskResponse(AnswerEnvelope):
    workflow: Workflow
    elapsed_s: float = Field(description="Seconds the whole request took on the server")


# ------------------------------------------------------------------------------- health


class StoreHealth(BaseModel):
    backend: str = Field(examples=["sqlite"])
    counts: dict[str, int] = Field(description="Rows of each kind the store holds")


class ModelHealth(BaseModel):
    status: str = Field(description="`loaded`, `not_loaded` (loads on first use) or `unavailable`")
    name: str = ""
    detail: str = ""


class LlmHealth(BaseModel):
    base_url: str
    model: str
    contacted: bool = Field(
        False, description="Always false: the health check does not call the model server"
    )


class Limits(BaseModel):
    max_upload_bytes: int
    query_max_chars: int
    search_max_top_k: int
    ask_max_top_k: int
    page_size_max: int
    accepted_content: list[str]


class Health(BaseModel):
    status: str = Field(examples=["ok"])
    version: str
    store: StoreHealth
    embedder: ModelHealth
    reranker: str = Field(description="One line: INSTALLED or NOT INSTALLED, and which model")
    llm: LlmHealth
    ingests_running: int
    register_enabled: bool
    limits: Limits
