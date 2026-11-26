"""Adapter: the ProofLayer engine as a system under test.

It answers two of the harness's three questions. (a) "Which documents do you rank highest for
this question?", with four retrievers of the engine:

    pl_keyword         word search (SQLite FTS5, BM25) over the engine's chunks
    pl_vector          search by meaning (bge-small-en-v1.5 vectors of the chunks)
    pl_hybrid          the two merged by reciprocal rank fusion
    pl_hybrid_rerank   the hybrid list reordered by a small cross-encoder

(c) "Answer the whole question: your cited claims, and what it cost" (`run_question`, added in
build step 12): the engine's plain pipeline, `prooflayer.pipeline.answer_question`, with the
hybrid retriever, the model named by the `PROOFLAYER_LLM_*` variables and the rule checker.
A claim the checker kept is `reported`; a claim it dropped is handed over too, marked not
reported, so the harness can see what was withheld.

It has no support judge of its own for (b): the harness reports that as "not built".

How a benchmark document becomes engine data. A corpus document is a title and a list of
passages. They are written out as plain text (title first, a blank line between passages),
parsed by the engine's own `PlainTextParser`, cut by its own `StructureChunker` and saved in
its own SQLite store. So what is measured is the engine as built, not a shortcut around it.

The engine ranks CHUNKS and the benchmark judges DOCUMENTS. A document's place is the place
of its best chunk: the chunk list is read from the top and each document is taken the first
time it appears.

Chunking and embedding 325 documents takes minutes, so the store is kept in a cache folder
whose name is a hash of everything it depends on (corpus content, parser, chunker, embedding
model). Change any of them and a new folder is built; a stale store cannot be picked up.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import sqlalchemy as sa

from evalbench import dense
from evalbench.adapters.base import (
    Adapter,
    AdapterError,
    CitedClaim,
    QuestionRun,
    RankedDocs,
    RetrieverSkipped,
    SupportVerdict,
)
from evalbench.schema import CorpusDocument, QuestionItem, SupportItem, SupportLabel
from prooflayer.chunk import StructureChunker
from prooflayer.generate import (
    DEFAULT_CONTEXT_CHARS,
    MAX_CLAIMS,
    SYSTEM_PROMPT,
    OpenAICompatibleClient,
    QuoteGenerator,
)
from prooflayer.ingest import PlainTextParser
from prooflayer.models import (
    AbstainReason,
    Answer,
    Chunk,
    Claim,
    Evidence,
    RetrievalQuery,
    SearchFilter,
    SourceSpan,
)
from prooflayer.pipeline import answer_question
from prooflayer.retrieve import (
    RRF_K,
    HybridRetriever,
    KeywordRetriever,
    ModelNotInstalled,
    OnnxCrossEncoderReranker,
    OnnxEmbedder,
    RerankingRetriever,
    VectorRetriever,
    reranker_status,
    text_to_embed,
)
from prooflayer.store import SqliteStore
from prooflayer.verify import VERIFIER_VERSION, RuleVerifier
from prooflayer.verify.locate import find_quote

PL_KEYWORD = "pl_keyword"
PL_VECTOR = "pl_vector"
PL_HYBRID = "pl_hybrid"
PL_HYBRID_RERANK = "pl_hybrid_rerank"
PLANNED = (PL_KEYWORD, PL_VECTOR, PL_HYBRID, PL_HYBRID_RERANK)

CACHE = Path("var/evalbench/prooflayer")
CACHE_SCHEMA = "evalbench.prooflayer/1"
COLLECTION = "evalbench"
# How many chunks are read from the top of a chunk ranking to find K documents. 200 is the
# most one `RetrievalQuery` may ask for. If 200 chunks hold fewer than K different documents
# the ranking is shorter than K, and the result file shows that; nothing is padded.
CHUNK_DEPTH = 200
# How many chunks the cross-encoder reads per question. Each is one model call on the
# processor, so this is the knob that trades time for depth.
RERANK_DEPTH = 100
# A full question is answered with the hybrid retriever (the best mean in step 11, on
# provisional AI grades, and not told apart from the others) and this many chunks.
ANSWER_RETRIEVER = PL_HYBRID
ANSWER_TOP_K = 8


def document_text(doc: CorpusDocument) -> str:
    """A corpus document as the plain text the engine's parser reads."""
    parts = [doc.title.strip(), *(p.text.strip() for p in doc.passages)]
    return "\n\n".join(part for part in parts if part)


class ProofLayerAdapter(Adapter):
    name = "prooflayer"

    def __init__(
        self,
        *,
        cache: Path | str = CACHE,
        embedder: Any | None = None,
        reranker: Any | None = None,
        max_chars: int = 1200,
        overlap_chars: int = 150,
        progress: bool = False,
        client: Any | None = None,
        answer_top_k: int = ANSWER_TOP_K,
        answer_context_chars: int = DEFAULT_CONTEXT_CHARS,
    ) -> None:
        # `embedder` and `reranker` are for tests (tiny fakes). Left as None, the real models
        # are loaded the first time a retriever needs them, if their files are on the machine.
        # `client` is the language model for `run_question`; None = the engine's own client,
        # made from the PROOFLAYER_LLM_* variables the first time it is needed.
        self._client = client
        # How many chunks are retrieved for a question, and how many characters of them the
        # model is shown at most. Two runs with different values are different experiments;
        # both numbers go into the manifest of a recorded run (`run_settings`).
        self._answer_top_k = answer_top_k
        self._answer_context_chars = answer_context_chars
        self._cache = Path(cache)
        self._embedder = embedder
        self._reranker = reranker
        self._chunker = StructureChunker(max_chars=max_chars, overlap_chars=overlap_chars)
        self._parser = PlainTextParser()
        self._progress = progress
        self._corpus: Sequence[CorpusDocument] = ()
        self._store: SqliteStore | None = None
        self._doc_of: dict[str, str] = {}  # engine document id -> benchmark doc id
        # benchmark doc id -> its passages as (passage id, text with spaces squeezed)
        self._passages: dict[str, list[tuple[str, str]]] = {}
        self.chunks = 0
        self.store_built = False

    # ------------------------------------------------------------------ what can run
    def _embedder_problem(self) -> str | None:
        if self._embedder is not None:
            return None
        try:
            self._embedder = OnnxEmbedder()
        except (ModelNotInstalled, ImportError) as error:
            return f"skipped: the embedding model cannot be loaded: {error}"
        return None

    def _reranker_problem(self) -> str | None:
        if self._reranker is not None:
            return None
        status = reranker_status()
        return None if status.startswith("INSTALLED") else f"skipped: reranker {status}"

    def retrievers_planned(self) -> tuple[str, ...]:
        return PLANNED

    def retrievers_not_built(self) -> dict[str, str]:
        out: dict[str, str] = {}
        problem = self._embedder_problem()
        if problem:
            # Hybrid without vectors would be keyword search under another name. Say so.
            out.update({PL_VECTOR: problem, PL_HYBRID: problem, PL_HYBRID_RERANK: problem})
        elif self._reranker_problem():
            out[PL_HYBRID_RERANK] = self._reranker_problem() or ""
        return out

    def retrievers(self) -> tuple[str, ...]:
        missing = self.retrievers_not_built()
        return tuple(name for name in self.retrievers_planned() if name not in missing)

    def describe(self) -> dict[str, str | int | float | bool | None]:
        return {
            "name": self.name,
            "parser": self._parser.name,
            "chunker": self._chunker.name,
            "store": "prooflayer.store.SqliteStore",
        }

    def retriever_config(self, retriever: str) -> dict[str, str | int | float | bool | None]:
        base: dict[str, str | int | float | bool | None] = {
            "parser": self._parser.name,
            "chunker": self._chunker.name,
            "document_score": "place of its best chunk",
            "chunk_depth": CHUNK_DEPTH,
        }
        embedder = getattr(self._embedder, "name", None)
        if retriever == PL_KEYWORD:
            return {**base, "method": "any question word, SQLite FTS5 BM25 over heading and text"}
        if retriever == PL_VECTOR:
            return {**base, "method": "cosine similarity, exact search", "embedder": embedder}
        if retriever == PL_HYBRID:
            return {
                **base,
                "method": "reciprocal rank fusion of pl_keyword and pl_vector",
                "rrf_k": RRF_K,
                "embedder": embedder,
            }
        if retriever == PL_HYBRID_RERANK:
            return {
                **base,
                "method": "pl_hybrid, then a cross-encoder reorders its first chunks",
                "rrf_k": RRF_K,
                "embedder": embedder,
                "reranker": getattr(self._reranker, "name", None) or reranker_status(),
                "rerank_depth": RERANK_DEPTH,
            }
        return {}

    # ------------------------------------------------------------------ building the store
    def prepare(self, corpus: Sequence[CorpusDocument]) -> None:
        # Nothing is built here: a run that never searches should not pay for it.
        self._corpus = corpus
        self._passages = {}
        if self._store is not None:
            self._store.close()
        self._store = None

    def _facts(self) -> dict[str, Any]:
        self._embedder_problem()  # loads the embedder if it can be loaded
        return {
            "schema": CACHE_SCHEMA,
            "corpus_sha256": dense.corpus_checksum(self._corpus),
            "documents": len(self._corpus),
            "parser": self._parser.name,
            "chunker": self._chunker.name,
            "embedder": getattr(self._embedder, "name", None),
            "text": "title, then every passage, one blank line between",
        }

    def _ready(self) -> SqliteStore:
        if self._store is not None:
            return self._store
        if not self._corpus:
            raise AdapterError("the ProofLayer adapter was given no corpus to search")
        facts = self._facts()
        folder = dense.cache_folder(self._cache, facts)
        meta, docs, path = folder / "meta.json", folder / "docs.json", folder / "store.sqlite3"
        if meta.is_file() and docs.is_file() and path.is_file():
            try:
                same = json.loads(meta.read_text(encoding="utf-8"))["facts"] == facts
            except (json.JSONDecodeError, KeyError):
                same = False
            if same:
                self._doc_of = json.loads(docs.read_text(encoding="utf-8"))
                self._store = SqliteStore(path)
                self.chunks = self._store.counts()["chunks"]
                return self._store

        # Build from nothing. An interrupted build leaves no meta.json, so it is never reused.
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        store = SqliteStore(path)
        doc_of: dict[str, str] = {}
        total = 0
        for position, doc in enumerate(self._corpus, start=1):
            document = self._parser.parse(
                document_text(doc).encode("utf-8"), source_name=doc.doc_id, collection=COLLECTION
            )
            if document.document_id in doc_of:
                # The engine names a document by its bytes. Two corpus documents with the same
                # text would be ONE engine document, and one of them could never be ranked.
                raise AdapterError(
                    f"{doc.doc_id} and {doc_of[document.document_id]} have identical text"
                )
            doc_of[document.document_id] = doc.doc_id
            chunks = self._chunker.chunk(document)
            store.save_document(document, chunks)
            if self._embedder is not None and chunks:
                vectors = self._embedder.embed(
                    [text_to_embed(c.heading_path, c.text) for c in chunks], role="passage"
                )
                store.vector_index.add(chunks, vectors, collection=COLLECTION)
            total += len(chunks)
            if self._progress and position % 10 == 0:
                print(
                    f"  {position}/{len(self._corpus)} documents, {total} chunks", file=sys.stderr
                )
        docs.write_text(json.dumps(doc_of, sort_keys=True), encoding="utf-8")
        # Written last: this file is what marks the folder as complete.
        meta.write_text(
            json.dumps({"facts": facts, "chunks": total}, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        self._doc_of, self._store, self.chunks, self.store_built = doc_of, store, total, True
        return store

    # ------------------------------------------------------------------ (a) retrieval
    def _retriever(self, name: str) -> Any:
        store = self._ready()
        keyword = KeywordRetriever(store, store.keyword_index, name=PL_KEYWORD)
        if name == PL_KEYWORD:
            return keyword
        vector = VectorRetriever(store, store.vector_index, self._embedder, name=PL_VECTOR)
        if name == PL_VECTOR:
            return vector
        hybrid = HybridRetriever([keyword, vector], depth=CHUNK_DEPTH, name=PL_HYBRID)
        if name == PL_HYBRID:
            return hybrid
        if self._reranker is None:
            self._reranker = OnnxCrossEncoderReranker()
        return RerankingRetriever(hybrid, self._reranker, depth=RERANK_DEPTH, name=PL_HYBRID_RERANK)

    def retrieve(self, question: QuestionItem, retriever: str, k: int) -> RankedDocs:
        if retriever not in self.retrievers_planned():
            raise AdapterError(f"adapter '{self.name}' has no retriever '{retriever}'")
        problem = self.retrievers_not_built().get(retriever)
        if problem:
            # Never answered by another retriever under this one's name.
            raise RetrieverSkipped(problem)
        depth = RERANK_DEPTH if retriever == PL_HYBRID_RERANK else CHUNK_DEPTH
        hits = self._retriever(retriever).retrieve(
            RetrievalQuery(
                text=question.question, top_k=depth, where=SearchFilter(collection=COLLECTION)
            )
        )
        doc_ids: list[str] = []
        for hit in hits:
            doc_id = self._doc_of[hit.chunk.document_id]
            if doc_id not in doc_ids:
                doc_ids.append(doc_id)
            if len(doc_ids) == k:
                break
        return RankedDocs(question_id=question.item_id, retriever=retriever, doc_ids=tuple(doc_ids))

    # ------------------------------------------------------------------ (c) a full question
    def _model_client(self) -> Any:
        if self._client is None:
            self._client = OpenAICompatibleClient()
        return self._client

    def _generator(self, client: Any) -> QuoteGenerator:
        return QuoteGenerator(client, max_context_chars=self._answer_context_chars)

    def model_facts(self) -> dict[str, str | int | float | bool | None]:
        client = self._model_client()
        real = isinstance(client, OpenAICompatibleClient)
        host = urlparse(getattr(client, "base_url", "")).hostname or ""
        return {
            "model": client.model,
            "backend": getattr(client, "name", type(client).__name__),
            "temperature": getattr(client, "temperature", None),
            "verifier_version": VERIFIER_VERSION,
            "prompt_hash": hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest(),
            # "Local" is decided from the address. No API charge is not the same as no cost.
            "runs_locally": host in {"localhost", "127.0.0.1", "::1"} if real else True,
            # A scripted stand-in tests the plumbing. Its output is never a result.
            "is_result": real,
        }

    def run_settings(self) -> dict[str, str | int | float | bool | None]:
        client = self._model_client()
        generator = self._generator(client)
        return {
            "pipeline": "prooflayer.pipeline.answer_question (plain functions, one model call)",
            "retriever": ANSWER_RETRIEVER,
            "top_k_chunks": self._answer_top_k,
            "chunker": self._chunker.name,
            "generator": generator.name,
            "max_claims": MAX_CLAIMS,
            "max_context_chars": generator.max_context_chars,
            "llm_max_tokens": generator.max_tokens,
            "llm_timeout_s": getattr(client, "timeout_s", None),
            "llm_max_retries": getattr(client, "max_retries", None),
            "keep_partial": True,
        }

    def _benchmark_passage(self, doc_id: str, quote: str, chunk: Chunk | None) -> str | None:
        """The id of the BENCHMARK passage a quote sits in, or None if it sits in no single one.

        The harness matches a claim to a required fact by passage id ("same document, same
        passage"). The engine does not know those ids: it cut the document into its own
        chunks, and one chunk can hold several benchmark passages. So the quote is looked up
        in the document's passages. Spaces and line breaks are squeezed on both sides because
        the parser may have changed them. None is returned for a quote out of the title, or
        one that runs across two passages; the claim then cannot match any required fact,
        and the run counts how often that happened.
        """
        if not self._passages:
            self._passages = {
                d.doc_id: [(p.passage_id, " ".join(p.text.split())) for p in d.passages]
                for d in self._corpus
            }
        exact = quote
        if chunk is not None:
            # The checker accepts a quote that differs from the source in small ways (a
            # different dash, say). Take the source's own characters, not the model's.
            place = find_quote(chunk.text, quote)
            if place is not None:
                exact = chunk.text[place[0] : place[1]]
        needle = " ".join(exact.split())
        for passage_id, text in self._passages.get(doc_id, []):
            if needle and needle in text:
                return passage_id
        return None

    def _cited(self, claim: Claim, chunks: dict[str, Chunk], *, reported: bool) -> CitedClaim:
        # The harness's shape holds one quote per claim; the engine's generator gives one.
        evidence = claim.evidence[0] if claim.evidence else None
        # A citation of a passage that was never shown has no benchmark document.
        doc_id = self._doc_of.get(evidence.document_id, "") if evidence else ""
        passage_id = None
        if evidence and doc_id:
            passage_id = self._benchmark_passage(
                doc_id, evidence.quote, chunks.get(evidence.chunk_id)
            )
        return CitedClaim(
            statement=claim.statement,
            quote=evidence.quote if evidence else "",
            doc_id=doc_id,
            # No benchmark passage found: hand over the engine's chunk id, which matches no
            # required fact. That is the honest outcome, and it is counted in `details`.
            passage_id=passage_id or (evidence.chunk_id if evidence else ""),
            verdict=SupportLabel(claim.support.value),
            reported=reported,
        )

    def cited_claims(self, answer: Answer) -> tuple[list[CitedClaim], list[CitedClaim]]:
        """An engine answer's claims in the harness's shape: (reported, withheld).

        Public because a stored answer can be scored again without a model, for example an
        agent run replayed from its trace (`benchmarks/prooflayer/agent_retry_ablation.py`).
        """
        self._ready()  # the map from engine document id to benchmark doc id is made there
        chunks = {hit.chunk.chunk_id: hit.chunk for hit in answer.retrieved}
        kept = [self._cited(c, chunks, reported=True) for c in answer.claims]
        dropped = [self._cited(c, chunks, reported=False) for c in answer.dropped]
        return kept, dropped

    def _answer(
        self, question: QuestionItem, client: Any, retriever: Any
    ) -> tuple[Answer, dict[str, Any], dict[str, float] | None]:
        """Produce the engine's answer to one question: the ONE place a variant differs.

        Returns the answer, extra facts for the question's `details`, and the time per stage
        (None = let `run_question` split it into model time and the rest). The agent adapter
        (`evalbench.adapters.prooflayer_agent`) overrides this and nothing else of the run,
        so both systems are turned into the harness's shapes by the same code.
        """
        answer = answer_question(
            question.question,
            retriever=retriever,
            generator=self._generator(client),
            verifier=RuleVerifier(),
            top_k=self._answer_top_k,
            where=SearchFilter(collection=COLLECTION),
        )
        return answer, {}, None

    # ------------------------------------------------------------------ (b) support
    def judge_support(self, item: SupportItem) -> SupportVerdict:
        """The engine's rule verifier on one support item. No model, no store, no corpus.

        The item carries its own passage text, so the passage becomes ONE engine chunk and the
        statement ONE unverified engine claim with its quote. This is the same `RuleVerifier`
        the engine's pipeline runs on a model's claims, reached with nothing of PatentFlow in
        between. (PatentFlow's adapter reaches the same rules through its bridge, so on one
        item the two adapters are expected to agree; a difference would be a wiring bug.)
        """
        if not item.passage_text:
            # None = nothing exists at the cited address. An empty text cannot be an engine
            # chunk (a chunk holds at least one character) and cannot hold a quote either.
            return SupportVerdict(
                item_id=item.item_id,
                label=SupportLabel.invalid_citation,
                detail="failed: citation_exists",
            )
        chunk = Chunk(
            chunk_id=item.passage_id,
            document_id=item.doc_id,
            ordinal=0,
            text=item.passage_text,
            # One span over the whole text. The page number is made up: a benchmark passage
            # has no page, and the verdict does not depend on it.
            spans=[
                SourceSpan(
                    document_id=item.doc_id,
                    page_number=1,
                    char_start=0,
                    char_end=len(item.passage_text),
                )
            ],
            chunker="evalbench_item",
        )
        claim = Claim(
            claim_id=item.item_id,
            statement=item.statement,
            evidence=[Evidence(chunk_id=chunk.chunk_id, document_id=item.doc_id, quote=item.quote)],
        )
        checked = RuleVerifier().verify(claim, {chunk.chunk_id: chunk})
        failed = [c.name for c in checked.checks if not c.passed]
        return SupportVerdict(
            item_id=item.item_id,
            label=SupportLabel(checked.support.value),
            detail=("failed: " + ", ".join(failed)) if failed else "all checks passed",
        )

    def run_question(self, question: QuestionItem) -> QuestionRun:
        """The engine's pipeline on one question, over the dataset corpus."""
        problem = self.retrievers_not_built().get(ANSWER_RETRIEVER)
        if problem:
            raise AdapterError(f"cannot answer: retriever '{ANSWER_RETRIEVER}' {problem}")
        client = self._model_client()
        retriever = self._retriever(ANSWER_RETRIEVER)

        started = time.perf_counter()
        answer, extra_details, stages = self._answer(question, client, retriever)
        latency = time.perf_counter() - started

        if answer.abstain_reason is AbstainReason.model_error:
            # The model failed. That is a failed question, not "the system found nothing":
            # scoring it as an empty answer would hide the failure inside a recall figure.
            raise AdapterError(f"the model failed: {answer.abstain_detail}")

        doc_ids: list[str] = []
        for hit in answer.retrieved:
            doc_id = self._doc_of[hit.chunk.document_id]
            if doc_id not in doc_ids:
                doc_ids.append(doc_id)
        chunks = {hit.chunk.chunk_id: hit.chunk for hit in answer.retrieved}
        kept, dropped = self.cited_claims(answer)
        # A kept claim still carrying a chunk id is one no benchmark passage was found for.
        unplaced = sum(1 for c in kept if c.passage_id in chunks)
        usage = answer.usage
        model_s = usage.latency_s if usage else 0.0
        measured = self.model_facts()["is_result"]
        return QuestionRun(
            question_id=question.item_id,
            claims=(*kept, *dropped),
            retrieved_doc_ids=tuple(doc_ids),
            latency_s=latency,
            stage_latency_s=stages
            or {
                "generate": round(model_s, 3),
                "retrieve_and_verify": round(max(0.0, latency - model_s), 3),
            },
            # A stand-in's token counts are made up, so they are reported as not measured.
            prompt_tokens=usage.prompt_tokens if usage and measured else None,
            completion_tokens=usage.completion_tokens if usage and measured else None,
            model=client.model,
            details={
                "status": "completed",
                "abstained": answer.abstained,
                "abstain_reason": answer.abstain_reason.value if answer.abstain_reason else None,
                "answer_support": answer.support.value,
                "chunks_read": len(answer.retrieved),
                # Kept claims whose quote sits in no single benchmark passage: they cannot
                # match a required fact whatever they say.
                "claims_without_benchmark_passage": unplaced,
                # How the claims split, so "claims that failed checking" can be counted from
                # the result file: kept as supported, kept and marked partial, withheld.
                "claims_supported": sum(1 for c in answer.claims if c.support.value == "supported"),
                "claims_partial": sum(1 for c in answer.claims if c.support.value == "partial"),
                "claims_dropped": len(answer.dropped),
                "model_calls": usage.model_calls if usage else 0,
                **extra_details,
            },
        )


# ---------------------------------------------------------------------------------------
# The same chunks in PostgreSQL: keyword search only
# ---------------------------------------------------------------------------------------

PL_KEYWORD_PG = "pl_keyword_pg"
PG_URL_ENV = "EVALBENCH_PROOFLAYER_PG_URL"
# The local development container (`bash deploy/dev/pg.sh up`): it listens on 127.0.0.1 only
# and its password is the one written in that script. A database of its own, so a benchmark
# run never touches the database a person works in.
PG_DEFAULT_URL = "postgresql+psycopg://prooflayer:prooflayer@127.0.0.1:8632/prooflayer_evalbench"


class ProofLayerPostgresAdapter(ProofLayerAdapter):
    """The engine's keyword search on PostgreSQL (`ts_rank`), to hold against SQLite's BM25.

    WHY a second adapter: the two databases rank keyword hits differently, and PostgreSQL's
    ranking is not BM25 (`docs/DECISIONS.md` entry 15). Same parser, same chunker, same
    chunks; only the store differs. One retriever, `pl_keyword_pg`. No vectors are written:
    vector search gives the same cosines on both back ends, so it would measure nothing new.
    """

    name = "prooflayer-postgres"

    def __init__(self, *, url: str | None = None, **settings: Any) -> None:
        super().__init__(**settings)
        self._url = url or os.environ.get(PG_URL_ENV, PG_DEFAULT_URL)
        self._problem: str | None = None

    def retrievers_planned(self) -> tuple[str, ...]:
        return (PL_KEYWORD_PG,)

    def retrievers_not_built(self) -> dict[str, str]:
        return {PL_KEYWORD_PG: self._problem} if self._problem else {}

    def describe(self) -> dict[str, str | int | float | bool | None]:
        return {**super().describe(), "store": "prooflayer.store.postgres.PostgresStore"}

    def retriever_config(self, retriever: str) -> dict[str, str | int | float | bool | None]:
        if retriever != PL_KEYWORD_PG:
            return {}
        return {
            "parser": self._parser.name,
            "chunker": self._chunker.name,
            "document_score": "place of its best chunk",
            "chunk_depth": CHUNK_DEPTH,
            "method": "any question word, PostgreSQL ts_rank (normalization 1) over heading and text",
        }

    def _ready(self) -> Any:
        if self._store is not None:
            return self._store
        if not self._corpus:
            raise AdapterError("the ProofLayer adapter was given no corpus to search")
        from prooflayer.store.postgres import PostgresStore, upgrade

        target = sa.make_url(self._url)
        try:
            # CREATE DATABASE cannot run inside a transaction, hence AUTOCOMMIT.
            admin = sa.create_engine(
                target.set(database="postgres"),
                isolation_level="AUTOCOMMIT",
                connect_args={"connect_timeout": 3},
            )
            with admin.connect() as conn:
                exists = conn.execute(
                    sa.text("SELECT 1 FROM pg_database WHERE datname = :name"),
                    {"name": target.database},
                ).scalar()
                if not exists:
                    conn.execute(sa.text(f'CREATE DATABASE "{target.database}"'))
            admin.dispose()
            upgrade(self._url)
            store = PostgresStore(self._url)
        except sa.exc.OperationalError as error:
            first_line = str(error.orig).strip().splitlines()[0] if error.orig else "no detail"
            self._problem = (
                f"skipped: PostgreSQL is not reachable at {target.host}:{target.port} "
                f"({first_line}); start it with: bash deploy/dev/pg.sh up"
            )
            raise RetrieverSkipped(self._problem) from error

        doc_of: dict[str, str] = {}
        expected: dict[str, tuple[Any, list]] = {}
        for doc in self._corpus:
            document = self._parser.parse(
                document_text(doc).encode("utf-8"), source_name=doc.doc_id, collection=COLLECTION
            )
            if document.document_id in doc_of:
                raise AdapterError(
                    f"{doc.doc_id} and {doc_of[document.document_id]} have identical text"
                )
            doc_of[document.document_id] = doc.doc_id
            expected[document.document_id] = (document, self._chunker.chunk(document))
        total = sum(len(chunks) for _, chunks in expected.values())
        # The database is reused only if it holds exactly these documents and this many chunks.
        # A document id is a hash of the text, so the same ids means the same texts.
        stored = {d.document_id for d in store.list_documents(collection=COLLECTION)}
        if stored != set(expected) or store.counts()["chunks"] != total:
            for document_id in stored:
                store.delete_document(document_id)
            for position, (document, chunks) in enumerate(expected.values(), start=1):
                store.save_document(document, chunks)
                if self._progress and position % 25 == 0:
                    print(f"  {position}/{len(expected)} documents saved", file=sys.stderr)
            self.store_built = True
        self._doc_of, self._store, self.chunks = doc_of, store, total
        return store

    def _retriever(self, name: str) -> Any:
        store = self._ready()
        return KeywordRetriever(store, store.keyword_index, name=PL_KEYWORD_PG)
