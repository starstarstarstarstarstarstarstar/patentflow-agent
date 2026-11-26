"""PatentFlow on the ProofLayer engine: the one place where the two data models meet.

WHY this file exists (build step 15, `docs/prooflayer/SPEC.md` sections 6 and 7): PatentFlow
keeps its own classes (`PatentDocument`, `Passage`, `ExtractedFact`, `Verification`) because
its reports, its review page and its saved runs are built on them. The engine has its own
(`Document`, `Chunk`, `Claim`, `Evidence`). This module converts between them, so the rest of
PatentFlow never has to know the engine's classes, and the engine never imports PatentFlow.

What the bridge does when the setting `PATENTFLOW_ENGINE_RETRIEVAL` is `on`:

1. STORAGE. Every document a run keeps is saved in an engine store (one SQLite file): the
   document as ONE page whose blocks are the passages, and one chunk per passage. A citation
   then has an exact place: page 1, from character X to character Y of the page text.
2. RETRIEVAL. "Which passages of this long document go to the model" is answered by the
   engine's `KeywordRetriever` over the document's chunks instead of PatentFlow's own index.
3. VERIFICATION. A fact is turned into an engine `Claim` with one `Evidence`, checked by the
   engine's `RuleVerifier`, and the verdict is copied back into a `Verification`. The rules
   are the same code the old path calls (they moved to the engine in step 08), so the verdict
   must be the same; `tests/test_engine_bridge.py` and the step 15 table check that it is.

The old path stays: with the setting `off` nothing in this file runs.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from patentflow.pipeline.verification import check_fact as check_fact_old_path
from patentflow.schemas import (
    CheckResult,
    ExtractedFact,
    Passage,
    PatentDocument,
    SupportStatus,
    Verification,
)
from prooflayer.ids import document_id_for, sha256_hex, stable_id
from prooflayer.models import (
    BlockDraft,
    Chunk,
    Claim,
    Document,
    Evidence,
    RetrievalQuery,
    SearchFilter,
    SourceSpan,
    page_from_blocks,
)
from prooflayer.retrieve.retrievers import KeywordRetriever
from prooflayer.store.sqlite import SqliteStore
from prooflayer.verify.rule_verifier import RuleVerifier

# The engine searches documents by collection. All of PatentFlow's go into this one.
COLLECTION = "patentflow"
PARSER = "patentflow-bridge/1"
CHUNKER = "patentflow-passage/1"
MEDIA_TYPE = "application/x-patentflow-passages"
# The engine accepts at most this many results for one search (`RetrievalQuery.top_k`).
MAX_TOP_K = 200


def to_engine(doc: PatentDocument, collection: str = COLLECTION) -> tuple[Document, list[Chunk]]:
    """One PatentFlow document as an engine document plus one chunk per passage.

    The page text is the passages joined by a blank line, in the order PatentFlow holds them.
    `page_from_blocks` does the offset arithmetic (it is written once, in the engine). A
    passage with no text at all cannot be a block or a chunk and is left out; it could not be
    quoted from anyway.
    """
    passages = [p for p in doc.passages if p.text]
    if not passages:
        raise ValueError(f"{doc.publication_number}: no passage has any text, nothing to store")
    # The id depends on the content: the same document with the same passages gives the same
    # id, so saving it twice changes nothing. A different selection of passages is a
    # different document to the engine, which is correct: the page text differs.
    digest = sha256_hex(
        "\x1f".join(
            [doc.publication_number, *(f"{p.passage_id}\x1e{p.text}" for p in passages)]
        ).encode("utf-8")
    )
    document_id = document_id_for(collection, digest)
    page = page_from_blocks(
        document_id, 1, [BlockDraft(text=p.text, section=p.section) for p in passages]
    )
    document = Document(
        document_id=document_id,
        collection=collection,
        title=doc.title,
        source_name=doc.publication_number,
        media_type=MEDIA_TYPE,
        sha256=digest,
        parser=PARSER,
        pages=[page],
        metadata={"publication_number": doc.publication_number, "provider": doc.provider},
    )
    chunks = [
        Chunk(
            chunk_id=stable_id("chk", document_id, passage.passage_id),
            document_id=document_id,
            ordinal=i,
            text=passage.text,
            spans=[
                SourceSpan(
                    document_id=document_id,
                    page_number=1,
                    char_start=block.char_start,
                    char_end=block.char_end,
                )
            ],
            chunker=CHUNKER,
            # The way back from an engine chunk to PatentFlow's passage.
            metadata={"passage_id": passage.passage_id, "section": passage.section},
        )
        for i, (passage, block) in enumerate(zip(passages, page.blocks, strict=True))
    ]
    return document, chunks


def fact_to_claim(fact: ExtractedFact, chunk: Chunk) -> Claim:
    """An extracted fact as an unverified engine claim with its one quote."""
    attributes = {
        "publication_number": fact.publication_number,
        "passage_id": fact.passage_id,
        "category": getattr(fact.category, "value", str(fact.category)),
    }
    if fact.value is not None:
        attributes["value"] = fact.value
    if fact.unit is not None:
        attributes["unit"] = fact.unit
    return Claim(
        claim_id=fact.fact_id,
        statement=fact.statement,
        evidence=[
            Evidence(chunk_id=chunk.chunk_id, document_id=chunk.document_id, quote=fact.quote)
        ],
        attributes=attributes,
    )


def verification_from_claim(fact: ExtractedFact, claim: Claim) -> Verification:
    """The engine's verdict in PatentFlow's own class, so it is saved and shown as before."""
    checks = [CheckResult(name=c.name, passed=c.passed, detail=c.detail) for c in claim.checks]
    # The engine names the chunk in its first check. PatentFlow's reports name the passage.
    if checks and checks[0].name == "citation_exists" and checks[0].passed:
        checks[0] = CheckResult(name="citation_exists", passed=True, detail=fact.passage_id)
    return Verification(
        fact_id=fact.fact_id,
        status=SupportStatus(claim.support.value),
        checks=checks,
        warnings=list(claim.warnings),
    )


class EngineBridge:
    """The engine objects one PatentFlow process works with."""

    def __init__(self, store: SqliteStore | None = None) -> None:
        self.store = store or SqliteStore(":memory:")
        # publication number -> (engine document, {passage id: chunk}), for the documents of
        # the run in hand. Filled by `add`.
        self._known: dict[str, tuple[Document, dict[str, Chunk]]] = {}
        # fact id -> the checked claim. It holds what a `Verification` cannot: the exact
        # place of the quote (`claim.evidence[0].spans`).
        self.claims: dict[str, Claim] = {}

    @classmethod
    def at(cls, path: Path | str) -> EngineBridge:
        """A bridge whose store is the SQLite file at `path` (made if it is not there)."""
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        return cls(SqliteStore(path))

    # ------------------------------------------------------------------ storage
    def add(self, doc: PatentDocument) -> Document:
        """Save a document and its passages in the engine store; return the engine document."""
        document, chunks = to_engine(doc)
        self.store.save_document(document, chunks)
        self._known[doc.publication_number] = (
            document,
            {str(c.metadata["passage_id"]): c for c in chunks},
        )
        return document

    def chunk_for(self, publication_number: str, passage_id: str) -> Chunk | None:
        known = self._known.get(publication_number)
        return known[1].get(passage_id) if known else None

    # ------------------------------------------------------------------ retrieval
    @staticmethod
    def rank_passages(doc: PatentDocument, terms: list[str], limit: int) -> list[str]:
        """Passage ids of ONE document, best match first, by the engine's keyword retriever.

        WHY a small store of its own, in memory, for each document: BM25 gives a rare word
        more weight than a common one, and SQLite counts "rare" over EVERYTHING in the index.
        If the passages were ranked inside the big store, the order would depend on which
        other documents happen to be saved there, and the same run would give a different
        answer on another day. With only this document's passages in the index, the order
        depends on this document alone. (The old path does the same: a fresh `CorpusIndex`
        per document.)
        """
        try:
            document, chunks = to_engine(doc)
        except ValueError:
            return []
        scratch = SqliteStore(":memory:")
        try:
            scratch.save_document(document, chunks)
            # The engine reduces the query to plain words and matches ANY of them. The terms
            # are joined with a space: "mAh/g" becomes the words "mah" and "g".
            text = " ".join(t for t in terms if t.strip())
            if not text.strip():
                return []
            hits = KeywordRetriever(scratch, scratch.keyword_index).retrieve(
                RetrievalQuery(
                    text=text,
                    top_k=max(1, min(limit, MAX_TOP_K)),
                    where=SearchFilter(document_ids=[document.document_id]),
                )
            )
            return [str(hit.chunk.metadata["passage_id"]) for hit in hits]
        finally:
            scratch.close()

    # ------------------------------------------------------------------ verification
    def check_fact(
        self,
        fact: ExtractedFact,
        documents: dict[str, PatentDocument],
        extra_label_words: frozenset[str] = frozenset(),
    ) -> Verification:
        """The engine's verdict on one fact, in PatentFlow's `Verification`.

        Same meaning as `patentflow.pipeline.verification.check_fact`. A fact that cites a
        passage the run does not hold is `invalid_citation` on both paths.
        """
        doc = documents.get(fact.publication_number)
        passage: Passage | None = doc.passage(fact.passage_id) if doc else None
        chunk = self.chunk_for(fact.publication_number, fact.passage_id)
        if doc is not None and passage is not None and chunk is None and passage.text:
            # The document was not saved yet (a run resumed after its retrieve stage, or a
            # caller that only verifies). Save it now and look again.
            self.add(doc)
            chunk = self.chunk_for(fact.publication_number, fact.passage_id)
        if doc is None or passage is None or chunk is None:
            return Verification(
                fact_id=fact.fact_id,
                status=SupportStatus.invalid_citation,
                checks=[
                    CheckResult(
                        name="citation_exists",
                        passed=False,
                        detail=f"passage {fact.passage_id!r} is not in "
                        f"{fact.publication_number} as retrieved in this run",
                    )
                ],
                warnings=[],
            )
        try:
            unchecked = fact_to_claim(fact, chunk)
        except ValidationError:
            # The engine's models refuse an empty statement or an empty quote when they are
            # built. The old path gives such a fact a verdict (the quote is "not found"), so
            # it is used for this one fact instead of failing the whole run.
            return check_fact_old_path(fact, documents, extra_label_words=extra_label_words)
        claim = RuleVerifier(extra_label_words).verify(unchecked, {chunk.chunk_id: chunk})
        self.claims[fact.fact_id] = claim
        verification = verification_from_claim(fact, claim)
        # Three warnings are about PatentFlow's sources, which the engine knows nothing of.
        # They are added here in the same words and the same order as on the old path.
        if passage.partial:
            verification.warnings.append("source passage is an excerpt, not the full section")
        if doc.machine_translation:
            verification.warnings.append("source text is a machine translation")
        if doc.is_fixture:
            verification.warnings.append("source is an offline fixture, not a live retrieval")
        return verification
