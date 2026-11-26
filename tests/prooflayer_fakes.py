"""Small in-memory stand-ins for every ProofLayer interface, for tests only.

Each is the simplest thing that satisfies its interface. They exist for two reasons:

1. To show, before the real parts are written, that the eleven interfaces fit together: a
   document can go from bytes to a verified answer through them (`test_prooflayer_interfaces.py`).
2. So that later tests of one real part (say, the hybrid retriever) can borrow stand-ins for the
   parts around it and need no database, no model and no graphics card.

None of this is good retrieval or good checking. The keyword index counts shared words; the
verifier only looks for the quote character by character.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence

import numpy as np

from prooflayer.ids import sha256_hex, stable_id
from prooflayer.interfaces import TextRole
from prooflayer.models import (
    AbstainReason,
    Answer,
    BlockDraft,
    BlockKind,
    BoundingBox,
    CheckResult,
    Chunk,
    Claim,
    Document,
    DocumentSummary,
    Evidence,
    IndexHit,
    OcrLine,
    RetrievalQuery,
    RetrievedChunk,
    SearchFilter,
    SourceSpan,
    SupportStatus,
    page_from_blocks,
)

_WORD = re.compile(r"[a-z0-9]+")


def words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


class TextParser:
    """Plain text: a form feed (the old "new page" character) starts a page, a blank line starts
    a block, and a block that begins with "# " is a heading."""

    name = "fake-text/1"

    def parse(self, data: bytes, *, source_name: str, collection: str = "default") -> Document:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(f"{source_name} is not UTF-8 text") from error
        document_id = stable_id("doc", sha256_hex(data))
        pages = []
        for number, page_text in enumerate(text.split("\f"), start=1):
            drafts = [
                BlockDraft(
                    text=part.strip(),
                    kind=BlockKind.heading if part.startswith("# ") else BlockKind.text,
                    heading_level=1 if part.startswith("# ") else None,
                )
                for part in page_text.split("\n\n")
                if part.strip()
            ]
            pages.append(page_from_blocks(document_id, number, drafts))
        return Document(
            document_id=document_id,
            collection=collection,
            title=source_name,
            source_name=source_name,
            media_type="text/plain",
            sha256=sha256_hex(data),
            parser=self.name,
            pages=pages,
        )


class ScriptedOcr:
    """Returns the lines it was given, whatever the image."""

    name = "fake-ocr/1"

    def __init__(self, lines: Sequence[str]):
        self._lines = list(lines)

    def read(self, image_png: bytes) -> list[OcrLine]:
        return [
            OcrLine(
                text=line, bbox=BoundingBox(x0=0, y0=20 * i, x1=100, y1=20 * i + 18), confidence=0.9
            )
            for i, line in enumerate(self._lines)
        ]


class BlockChunker:
    """One chunk per block, under the nearest heading above it."""

    name = "fake-block/1"

    def chunk(self, document: Document) -> list[Chunk]:
        chunks: list[Chunk] = []
        heading: list[str] = []
        for page in document.pages:
            for block in page.blocks:
                if block.kind is BlockKind.heading:
                    heading = [block.text]
                    continue
                ordinal = len(chunks)
                chunks.append(
                    Chunk(
                        chunk_id=stable_id("chk", document.document_id, self.name, ordinal),
                        document_id=document.document_id,
                        ordinal=ordinal,
                        text=block.text,
                        spans=[
                            SourceSpan(
                                document_id=document.document_id,
                                page_number=page.page_number,
                                char_start=block.char_start,
                                char_end=block.char_end,
                                bbox=block.bbox,
                            )
                        ],
                        heading_path=list(heading),
                        chunker=self.name,
                    )
                )
        return chunks


class HashEmbedder:
    """Each word lands in one of 32 slots chosen by a checksum of the word. Texts that share
    words share slots. Not a language model, but the same shape of output as one."""

    name = "fake-hash/1"
    dimension = 32

    def embed(self, texts: Sequence[str], *, role: TextRole) -> np.ndarray:
        out = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in words(text):
                # hashlib, not the built-in hash(): hash() of a string changes between runs.
                slot = int(hashlib.sha256(word.encode()).hexdigest(), 16) % self.dimension
                out[row, slot] += 1.0
            length = float(np.linalg.norm(out[row]))
            if length:
                out[row] /= length
        return out


class _Filtered:
    """Shared by the two fake indexes: remembers each chunk's document and collection."""

    def __init__(self) -> None:
        self._document_of: dict[str, str] = {}
        self._collection_of: dict[str, str] = {}

    def _remember(self, chunks: Sequence[Chunk], collection: str) -> None:
        for chunk in chunks:
            self._document_of[chunk.chunk_id] = chunk.document_id
            self._collection_of[chunk.chunk_id] = collection

    def _allowed(self, chunk_id: str, where: SearchFilter | None) -> bool:
        if where is None:
            return True
        if where.collection is not None and self._collection_of[chunk_id] != where.collection:
            return False
        return where.document_ids is None or self._document_of[chunk_id] in where.document_ids

    def _forget(self, document_id: str) -> list[str]:
        gone = [c for c, d in self._document_of.items() if d == document_id]
        for chunk_id in gone:
            del self._document_of[chunk_id]
            del self._collection_of[chunk_id]
        return gone


class MemoryKeywordIndex(_Filtered):
    """Score = how many different query words the chunk contains."""

    def __init__(self) -> None:
        super().__init__()
        self._words: dict[str, set[str]] = {}

    def add(self, chunks: Sequence[Chunk], *, collection: str) -> None:
        self._remember(chunks, collection)
        for chunk in chunks:
            self._words[chunk.chunk_id] = set(words(chunk.text))

    def search(
        self, query: str, *, top_k: int, where: SearchFilter | None = None
    ) -> list[IndexHit]:
        wanted = set(words(query))
        scored = [
            IndexHit(chunk_id=chunk_id, score=float(len(wanted & have)))
            for chunk_id, have in self._words.items()
            if wanted & have and self._allowed(chunk_id, where)
        ]
        # Ties are broken by id so that the order never depends on insertion order.
        return sorted(scored, key=lambda h: (-h.score, h.chunk_id))[:top_k]

    def remove_document(self, document_id: str) -> None:
        for chunk_id in self._forget(document_id):
            del self._words[chunk_id]


class MemoryVectorIndex(_Filtered):
    dimension = 32

    def __init__(self) -> None:
        super().__init__()
        self._vectors: dict[str, np.ndarray] = {}

    def add(self, chunks: Sequence[Chunk], vectors: np.ndarray, *, collection: str) -> None:
        if vectors.shape != (len(chunks), self.dimension):
            raise ValueError(f"expected {(len(chunks), self.dimension)}, got {vectors.shape}")
        self._remember(chunks, collection)
        for chunk, vector in zip(chunks, vectors, strict=True):
            self._vectors[chunk.chunk_id] = vector

    def search(
        self, vector: np.ndarray, *, top_k: int, where: SearchFilter | None = None
    ) -> list[IndexHit]:
        scored = [
            IndexHit(chunk_id=chunk_id, score=float(stored @ vector))
            for chunk_id, stored in self._vectors.items()
            if self._allowed(chunk_id, where)
        ]
        return sorted(scored, key=lambda h: (-h.score, h.chunk_id))[:top_k]

    def remove_document(self, document_id: str) -> None:
        for chunk_id in self._forget(document_id):
            del self._vectors[chunk_id]


class MemoryStore:
    def __init__(self) -> None:
        self._documents: dict[str, Document] = {}
        self._chunks: dict[str, Chunk] = {}
        self._answers: dict[str, Answer] = {}

    def save_document(self, document: Document, chunks: Sequence[Chunk]) -> None:
        self.delete_document(document.document_id)
        self._documents[document.document_id] = document
        for chunk in chunks:
            self._chunks[chunk.chunk_id] = chunk

    def get_document(self, document_id: str) -> Document | None:
        return self._documents.get(document_id)

    def list_documents(self, *, collection: str | None = None) -> list[DocumentSummary]:
        return [
            d.summary()
            for d in self._documents.values()
            if collection is None or d.collection == collection
        ]

    def delete_document(self, document_id: str) -> bool:
        if self._documents.pop(document_id, None) is None:
            return False
        for chunk in self.chunks_of(document_id):
            del self._chunks[chunk.chunk_id]
        return True

    def get_chunks(self, chunk_ids: Sequence[str]) -> list[Chunk]:
        return [self._chunks[c] for c in chunk_ids if c in self._chunks]

    def chunks_of(self, document_id: str) -> list[Chunk]:
        found = [c for c in self._chunks.values() if c.document_id == document_id]
        return sorted(found, key=lambda c: c.ordinal)

    def save_answer(self, answer: Answer) -> None:
        self._answers[answer.answer_id] = answer

    def get_answer(self, answer_id: str) -> Answer | None:
        return self._answers.get(answer_id)

    def close(self) -> None:
        pass


class KeywordRetriever:
    name = "fake-keyword"

    def __init__(self, index: MemoryKeywordIndex, store: MemoryStore):
        self._index = index
        self._store = store

    def retrieve(self, query: RetrievalQuery) -> list[RetrievedChunk]:
        hits = self._index.search(query.text, top_k=query.top_k, where=query.where)
        chunks = {c.chunk_id: c for c in self._store.get_chunks([h.chunk_id for h in hits])}
        return [
            RetrievedChunk(chunk=chunks[h.chunk_id], score=h.score, rank=rank, retriever=self.name)
            for rank, h in enumerate(hits, start=1)
        ]


class ShortestFirstReranker:
    """Puts the shortest chunk first. Only there to show that a reranker may reorder."""

    name = "fake-shortest-first"

    def rerank(
        self, query: str, hits: Sequence[RetrievedChunk], *, top_k: int | None = None
    ) -> list[RetrievedChunk]:
        ordered = sorted(hits, key=lambda h: (len(h.chunk.text), h.chunk.chunk_id))
        return [
            h.model_copy(update={"rank": rank, "retriever": f"{h.retriever}+{self.name}"})
            for rank, h in enumerate(ordered[:top_k], start=1)
        ]


class ScriptedGenerator:
    """Says what the test told it to say: a list of (statement, quote) pairs, each quote pinned
    on the best retrieved chunk. With an empty script, or nothing retrieved, it abstains."""

    name = "fake-scripted"

    def __init__(self, script: Sequence[tuple[str, str]]):
        self._script = list(script)

    def generate(self, question: str, context: Sequence[RetrievedChunk]) -> Answer:
        answer_id = stable_id("ans", question)
        if not context or not self._script:
            return Answer.abstain(
                answer_id=answer_id,
                question=question,
                reason=AbstainReason.no_evidence,
                detail="nothing retrieved" if not context else "nothing to say",
                retrieved=list(context),
            )
        top = context[0].chunk
        claims = [
            Claim(
                claim_id=stable_id("clm", answer_id, n),
                statement=statement,
                # No spans: a generator does not know where its quote sits, and is not trusted
                # to say. Finding the quote is the verifier's job.
                evidence=[
                    Evidence(chunk_id=top.chunk_id, document_id=top.document_id, quote=quote)
                ],
            )
            for n, (statement, quote) in enumerate(self._script)
        ]
        return Answer.from_claims(
            answer_id=answer_id,
            question=question,
            text=" ".join(c.statement for c in claims),
            claims=claims,
            retrieved=list(context),
        )


class ExactQuoteVerifier:
    """Supported if every quote is in its chunk character for character. Checks nothing else:
    it would pass a statement that contradicts its own quote. The real checker is step 08."""

    name = "fake-exact-quote/1"

    def verify(self, claim: Claim, chunks: Mapping[str, Chunk]) -> Claim:
        checks: list[CheckResult] = []
        located: list[Evidence] = []
        for evidence in claim.evidence:
            chunk = chunks.get(evidence.chunk_id)
            start = chunk.text.find(evidence.quote) if chunk is not None else -1
            if chunk is None or start < 0:
                why = "chunk not known" if chunk is None else "quote not in chunk"
                checks.append(CheckResult(name="quote_in_source", passed=False, detail=why))
                located.append(evidence.model_copy(update={"spans": []}))
                continue
            spans = chunk.locate(start, start + len(evidence.quote))
            checks.append(CheckResult(name="quote_in_source", passed=True))
            located.append(evidence.model_copy(update={"spans": spans}))
        all_found = bool(checks) and all(c.passed for c in checks)
        return claim.with_verdict(
            SupportStatus.supported if all_found else SupportStatus.invalid_citation,
            verifier=self.name,
            checks=checks,
            evidence=located,
        )
