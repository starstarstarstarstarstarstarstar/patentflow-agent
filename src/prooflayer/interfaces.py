"""The interfaces of the engine: what each part must be able to do, and nothing about how.

Each interface is a `typing.Protocol`. In plain words: a Protocol is a description of the
methods an object must have. Any class with those methods fits, WITHOUT inheriting from
anything here. That is why a 10-line stand-in in a test and a PostgreSQL-backed class in the
service can be handed to the same pipeline.

Why Protocols and not base classes (`abc.ABC`): one object often plays several parts. The SQLite
store is the `Store`, the `KeywordIndex` and the `VectorIndex` at once, because the rows and
their indexes have to change in one transaction. With Protocols that is just one class with all
the methods. See `docs/DECISIONS.md` entry 5.

A warning about `isinstance`: the interfaces are marked `@runtime_checkable`, so
`isinstance(thing, Retriever)` works, but it only checks that the methods EXIST by name. It
does not check their arguments or what they return. The real check is the tests that run each
implementation.

Nothing in this file does any work. The implementations arrive in later steps:
`docs/prooflayer/SPEC.md` section 3 says which folder holds which.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Literal, Protocol, runtime_checkable

import numpy as np

from prooflayer.models import (
    Answer,
    Chunk,
    Claim,
    Document,
    DocumentSummary,
    IndexHit,
    OcrLine,
    RetrievalQuery,
    RetrievedChunk,
    SearchFilter,
)

# Many embedding models want a question and a passage prepared differently (the model used here
# puts a fixed instruction in front of a question). The caller says which one it is handing in.
TextRole = Literal["query", "passage"]


@runtime_checkable
class Parser(Protocol):
    """Turns the bytes of a file into a `Document` with pages, blocks and tables."""

    name: str  # with its version, for example "pymupdf/1"; stored in `Document.parser`

    def parse(self, data: bytes, *, source_name: str, collection: str = "default") -> Document:
        """Raise `ValueError` for bytes this parser cannot read. Never return a partial document
        without saying so in `Document.metadata`."""
        ...


@runtime_checkable
class OcrEngine(Protocol):
    """Reads text from the picture of a page that has no text layer."""

    name: str

    def read(self, image_png: bytes) -> list[OcrLine]:
        """Lines in reading order. Boxes are in pixels of the image handed in."""
        ...


@runtime_checkable
class Chunker(Protocol):
    """Cuts a document into chunks. Every chunk must pass `models.chunk_problems`."""

    name: str  # with its version; stored in `Chunk.chunker`

    def chunk(self, document: Document) -> list[Chunk]: ...


@runtime_checkable
class Embedder(Protocol):
    """Turns texts into vectors so that texts about the same thing point the same way."""

    name: str
    dimension: int

    def embed(self, texts: Sequence[str], *, role: TextRole) -> np.ndarray:
        """An array of shape (len(texts), dimension), float32, each row of length 1."""
        ...


@runtime_checkable
class KeywordIndex(Protocol):
    """Word search over chunks, ranked by BM25."""

    def add(self, chunks: Sequence[Chunk], *, collection: str) -> None: ...

    def search(
        self, query: str, *, top_k: int, where: SearchFilter | None = None
    ) -> list[IndexHit]:
        """Best first. A higher score is a better match."""
        ...

    def remove_document(self, document_id: str) -> None: ...


@runtime_checkable
class VectorIndex(Protocol):
    """Nearest-vector search over chunks."""

    dimension: int

    def add(self, chunks: Sequence[Chunk], vectors: np.ndarray, *, collection: str) -> None:
        """`vectors[i]` belongs to `chunks[i]`."""
        ...

    def search(
        self, vector: np.ndarray, *, top_k: int, where: SearchFilter | None = None
    ) -> list[IndexHit]:
        """Best first. The score is the cosine similarity (1 = same direction)."""
        ...

    def remove_document(self, document_id: str) -> None: ...


@runtime_checkable
class Retriever(Protocol):
    """Finds the chunks most likely to answer a query. Keyword, vector and hybrid are all this."""

    name: str  # goes into every `RetrievedChunk.retriever`

    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        """Best first, ranks 1, 2, 3, ..., at most `query.top_k` of them."""
        ...


@runtime_checkable
class Reranker(Protocol):
    """Reads the query and each found chunk together and puts the chunks in a better order."""

    name: str

    def rerank(
        self, query: str, hits: Sequence[RetrievedChunk], *, top_k: int | None = None
    ) -> list[RetrievedChunk]: ...


@runtime_checkable
class Generator(Protocol):
    """Drafts an answer from retrieved chunks.

    What comes back is a DRAFT: its claims are `unverified`, and their quotes are what the model
    said it read, not what the document says. Nothing here is trusted until a `Verifier` has
    looked. A generator that cannot answer from the chunks returns `Answer.abstain(...)`.
    """

    name: str

    def generate(self, question: str, context: Sequence[RetrievedChunk]) -> Answer: ...


@runtime_checkable
class Verifier(Protocol):
    """Decides whether the quotes behind a claim are in the source and back the statement."""

    name: str  # with its version, for example "rules/4"; stored in `Claim.verifier`

    def verify(self, claim: Claim, chunks: Mapping[str, Chunk]) -> Claim:
        """A new claim with `support`, `checks` and located evidence filled in.

        `chunks` maps chunk id to chunk for every chunk the claim may cite. Evidence that names a
        chunk not in the mapping is an `invalid_citation`.
        """
        ...


@runtime_checkable
class Store(Protocol):
    """Keeps documents, chunks and answers. SQLite and PostgreSQL both sit behind this."""

    def save_document(self, document: Document, chunks: Sequence[Chunk]) -> None:
        """Save a document with its chunks in one transaction. Saving the same document id again
        replaces it: ingesting a file twice must not make duplicates."""
        ...

    def get_document(self, document_id: str) -> Document | None: ...

    def list_documents(self, *, collection: str | None = None) -> list[DocumentSummary]: ...

    def delete_document(self, document_id: str) -> bool:
        """Delete a document and everything that hangs on it. False if it was not there."""
        ...

    def get_chunks(self, chunk_ids: Sequence[str]) -> list[Chunk]:
        """In the order asked for. An unknown id is skipped, not an error."""
        ...

    def chunks_of(self, document_id: str) -> list[Chunk]: ...

    def save_answer(self, answer: Answer) -> None: ...

    def get_answer(self, answer_id: str) -> Answer | None: ...

    def close(self) -> None: ...


INTERFACES = (
    Parser,
    OcrEngine,
    Chunker,
    Embedder,
    KeywordIndex,
    VectorIndex,
    Retriever,
    Reranker,
    Generator,
    Verifier,
    Store,
)
