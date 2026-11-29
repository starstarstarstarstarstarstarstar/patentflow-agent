"""The PatentFlow adapter. THE ONLY FILE in this package that may import `patentflow`.

`tests/test_evalbench_boundary.py` fails the build if any other file does. That one rule is
what keeps the harness reusable: to test another system, write another file like this one.

What the adapter exposes:

- retriever `keyword_question`: PatentFlow's own keyword index (SQLite FTS5, BM25 ranking),
  built in memory from the dataset corpus each time, searched with the question's own words.
  No model is involved, so it belongs to the reproducible tier.
- retriever `keyword_planned_terms`: the same keyword index, searched with the search terms
  PatentFlow's plan stage wrote for the question. Writing a plan needs the language model, so
  each plan is recorded ONCE in the dataset (`pools/plans/<question id>.json`) and read back
  from then on. No recorded plan and no model: the retriever is skipped and says why.
- retriever `vector_search`: meaning-based search with the embedding model PatentFlow's art
  search already uses (bge-small, run on the processor). Local only: it needs two optional
  packages and the model files on this machine. If they are missing it is skipped and says
  why. It is never replaced by keyword search behind the reader's back.
- the support judge: PatentFlow's rule-based verifier (`check_fact`), again with no model.
- `run_question`: the full PatentFlow pipeline (plan, retrieve, extract, verify, summarise).
  This needs a language model and belongs to the recorded tier.

Together these are the three retrievers of docs/evalbench/SPEC.md, decision 4: `PLANNED`.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import re
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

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
from evalbench.labelling import question_hash
from evalbench.schema import CorpusDocument, QuestionItem, SupportItem, SupportLabel
from patentflow.artsearch import vectors
from patentflow.config import Settings, get_settings
from patentflow.engine_bridge import EngineBridge
from patentflow.llm import get_llm, prompts
from patentflow.pipeline.orchestrator import ResearchOrchestrator
from patentflow.pipeline.verification import VERIFIER_VERSION, check_fact
from patentflow.providers.uspto_bulk import UsptoBulkXmlProvider
from patentflow.retrieval.index import CorpusIndex
from patentflow.schemas import (
    SECTIONS,
    ExtractedFact,
    FactCategory,
    Passage,
    PatentDocument,
    ResearchRequest,
    SearchQuery,
    Stage,
)
from patentflow.storage.db import RunStore

KEYWORD_QUESTION = "keyword_question"
PLANNED_TERMS = "keyword_planned_terms"
VECTOR_SEARCH = "vector_search"
# The three retrievers a full pool is built from (SPEC decision 4), in the order they are named.
PLANNED = (KEYWORD_QUESTION, PLANNED_TERMS, VECTOR_SEARCH)

# Where a recorded plan lives inside the dataset folder.
PLANS_DIR = "pools/plans"
PLAN_SCHEMA = "evalbench.plan/1"

# The embedding model of PatentFlow's art search. A passage longer than this many tokens is
# represented by its beginning (art search embeds its paragraphs the same way).
EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
PASSAGE_MAX_TOKENS = 256
EMBEDDING_PACKAGES = ("onnxruntime", "tokenizers")
MODEL_FILES = ("tokenizer.json", "onnx/model.onnx")
# Passage vectors are kept here, relative to the folder the command is run from. `var/` is
# git-ignored: the cache is rebuilt from the corpus, it is not part of the dataset.
DENSE_CACHE = Path("var/evalbench/dense")


def vector_search_problem() -> str | None:
    """Why `vector_search` cannot run on this machine, or None when it can.

    Checked without loading anything heavy: are the two optional packages installed, and are
    the model files in the Hugging Face cache?
    """
    missing = [name for name in EMBEDDING_PACKAGES if importlib.util.find_spec(name) is None]
    if missing:
        return (
            f"skipped: optional package(s) not installed: {', '.join(missing)} "
            "(pip install -e '.[artsearch]')"
        )
    try:
        folder = vectors.model_dir()
    except RuntimeError as e:
        return f"skipped: {e} (the embedding model files are not on this machine)"
    absent = [name for name in MODEL_FILES if not (folder / name).is_file()]
    if absent:
        return f"skipped: embedding model file(s) missing in {folder.name}: {', '.join(absent)}"
    return None


class BgeEncoder:
    """PatentFlow's art-search encoder, with the passage length limit set for this corpus."""

    def __init__(self) -> None:
        folder = vectors.model_dir()
        self._encoder = vectors.QueryEncoder(folder)
        # The art-search encoder cuts text at 512 tokens (it only ever encodes queries). Its
        # passages were embedded at 256 by a separate script; use the same limit here.
        self._encoder.tok.enable_truncation(PASSAGE_MAX_TOKENS)
        self.facts: dict[str, str | int] = {
            "model": EMBEDDING_MODEL,
            # The snapshot is the exact published version of the model files.
            "model_snapshot": folder.name,
            "max_tokens": PASSAGE_MAX_TOKENS,
            "min_chars": dense.MIN_CHARS,
            "pooling": "CLS token, unit length",
        }

    def encode(self, texts: list[str], *, query: bool) -> Any:
        # query=True puts the model's own instruction sentence in front of the text; the model
        # was trained to have questions marked this way and passages left bare.
        return self._encoder.encode(texts, query=query)


# Words of a question that say nothing about its topic. They are dropped before searching.
# The list is part of the retriever: change it and the ranking can change, so its hash is
# written into every pool (see `retriever_config`).
STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "by",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "such",
        "that",
        "the",
        "their",
        "there",
        "these",
        "this",
        "those",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "whose",
        "why",
        "will",
        "with",
        "would",
        "any",
        "each",
        "into",
        "than",
        "then",
        "used",
        "use",
        "using",
        "disclosed",
        "described",
    }
)

_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def question_terms(question: str) -> list[str]:
    """The search words of a question: lower case, no stop words, no repeats, in order.

    Example: "Which monomers are disclosed for the polyamide layer?"
             -> ["monomers", "polyamide", "layer"]
    """
    out: list[str] = []
    for word in _WORD.findall(question.lower()):
        # A single letter or digit matches almost every document and tells BM25 nothing.
        if len(word) < 2 or word in STOP_WORDS or word in out:
            continue
        out.append(word)
    return out


def to_patent_document(doc: CorpusDocument) -> PatentDocument:
    """Re-shape one dataset document into PatentFlow's own document model."""
    meta = doc.meta
    cpc = meta.get("cpc", [])
    return PatentDocument(
        publication_number=doc.doc_id,
        title=doc.title,
        # Dates are optional in PatentFlow; a missing key simply gives None.
        publication_date=meta.get("publication_date") or None,
        filing_date=meta.get("filing_date") or None,
        cpc=cpc if isinstance(cpc, list) else [cpc],
        provider="evalbench_corpus",
        passages=[
            Passage(
                passage_id=p.passage_id,
                publication_number=doc.doc_id,
                # PatentFlow refuses a section name it does not know. The section plays no
                # part in ranking or verifying, so an unknown one is filed under "description".
                section=p.section if p.section in SECTIONS else "description",
                text=p.text,
            )
            for p in doc.passages
        ],
    )


class PatentFlowAdapter(Adapter):
    name = "patentflow"

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        encoder: Any | None = None,
        dense_cache: Path | str | None = None,
        allow_mock_plans: bool = False,
    ) -> None:
        """`encoder`, `dense_cache` and `allow_mock_plans` exist for the tests.

        A test hands in a tiny fake encoder (so no model file is needed), a temporary cache
        folder, and may let the built-in mock model write plans. Outside the tests a plan
        written by the mock is refused: the mock is plumbing, its terms are not a real plan.
        """
        self._settings = settings
        self._corpus: Sequence[CorpusDocument] = ()
        self._provider: UsptoBulkXmlProvider | None = None
        self._encoder = encoder
        self._dense_cache = Path(dense_cache) if dense_cache else DENSE_CACHE
        self._allow_mock_plans = allow_mock_plans
        self._dataset: Path | None = None
        self._may_write = False
        self._written: list[str] = []
        # (passage matrix, owning document of each row), built the first time it is needed.
        self._vectors: tuple[Any, list[int]] | None = None
        self.vectors_built: bool | None = None  # True = embedded now, False = read from the cache

    # ------------------------------------------------------------------ identity
    def describe(self) -> dict[str, str | int | float | bool | None]:
        # Which of PatentFlow's two paths judges an item is part of what ran (build step 15).
        settings = self._settings or get_settings()
        if settings.engine_retrieval == "on":
            judge = "patentflow.engine_bridge.EngineBridge.check_fact (engine rules, no model)"
        else:
            judge = "patentflow.pipeline.verification.check_fact (rules, no model)"
        return {
            "name": self.name,
            "support_judge": judge,
            "verifier_version": VERIFIER_VERSION,
            "keyword_index": "SQLite FTS5, BM25, porter stemming, built in memory at run time",
        }

    # ------------------------------------------------------------------ corpus and index
    def use_dataset(self, folder: Path, *, may_write: bool) -> None:
        self._dataset = Path(folder)
        self._may_write = may_write
        self._written = []

    def files_written(self) -> tuple[str, ...]:
        return tuple(self._written)

    def prepare(self, corpus: Sequence[CorpusDocument]) -> None:
        # Building the index costs a few seconds, and a run that only judges support items
        # never searches. So keep the documents and build the index the first time it is used.
        self._corpus = corpus
        self._provider = None
        self._vectors = None

    def _index(self) -> CorpusIndex:
        if self._provider is None:
            if not self._corpus:
                raise AdapterError("the PatentFlow adapter was given no corpus to search")
            # ":memory:" = a throw-away database in RAM: nothing is written to disk, and the
            # index can never be out of date with the corpus file it was built from.
            provider = UsptoBulkXmlProvider(":memory:")
            provider.index.add_many([to_patent_document(d) for d in self._corpus])
            self._provider = provider
        return self._provider.index

    # ------------------------------------------------------------------ (a) retrieval
    def _vector_problem(self) -> str | None:
        # A test's fake encoder needs neither the packages nor the model files.
        return None if self._encoder is not None else vector_search_problem()

    def retrievers_planned(self) -> tuple[str, ...]:
        return PLANNED

    def retrievers(self) -> tuple[str, ...]:
        # `keyword_planned_terms` is always listed: whether it can answer depends on the
        # question (is a plan recorded for it?), and it says so question by question.
        return tuple(n for n in PLANNED if n != VECTOR_SEARCH or self._vector_problem() is None)

    def retrievers_not_built(self) -> dict[str, str]:
        problem = self._vector_problem()
        return {VECTOR_SEARCH: problem} if problem else {}

    def retriever_config(self, retriever: str) -> dict[str, str | int | float | bool | None]:
        if retriever == KEYWORD_QUESTION:
            stop = hashlib.sha256(" ".join(sorted(STOP_WORDS)).encode()).hexdigest()
            return {
                "method": "any question word, BM25 over title (weight 3) and body (weight 1)",
                "stop_words_sha256": stop,
                "index": "patentflow.retrieval.index.CorpusIndex",
            }
        if retriever == PLANNED_TERMS:
            return {
                "method": (
                    "any search term of the recorded plan, BM25 over title (weight 3) and "
                    "body (weight 1); the plan's required terms are not used as a filter"
                ),
                # The model that wrote each plan is named in the plan file itself.
                "plans": f"{PLANS_DIR}/<question id>.json",
                "index": "patentflow.retrieval.index.CorpusIndex",
            }
        if retriever == VECTOR_SEARCH:
            if self._encoder is not None:
                facts = self._encoder.facts
                model, snapshot = facts["model"], facts.get("model_snapshot")
            else:
                # Not loaded yet: name the model files that WOULD be used, if they are there.
                model = EMBEDDING_MODEL
                snapshot = None if vector_search_problem() else vectors.model_dir().name
            return {
                "method": "cosine similarity; a document scores as its best passage; exact search",
                "model": model,
                "model_snapshot": snapshot,
                "max_tokens": PASSAGE_MAX_TOKENS,
                "min_chars": dense.MIN_CHARS,
                "local_only": True,
            }
        return {}

    def retrieve(self, question: QuestionItem, retriever: str, k: int) -> RankedDocs:
        if retriever == KEYWORD_QUESTION:
            doc_ids = self._keyword(question_terms(question.question), k)
        elif retriever == PLANNED_TERMS:
            doc_ids = self._keyword(self.plan_for(question)["search_terms"], k)
        elif retriever == VECTOR_SEARCH:
            doc_ids = self._vector(question.question, k)
        else:
            raise AdapterError(f"adapter '{self.name}' has no retriever '{retriever}'")
        return RankedDocs(question_id=question.item_id, retriever=retriever, doc_ids=doc_ids)

    def _keyword(self, terms: Sequence[str], k: int) -> tuple[str, ...]:
        if not terms:
            return ()
        # any_terms = a document matches if it holds ANY of the words; BM25 then puts the
        # documents that hold the rarer words, more often, at the top.
        found = self._index().search(SearchQuery(any_terms=list(terms), limit=k))
        return tuple(d.publication_number for d in found)

    # ------------------------------------------------------------------ vector search
    def _vector(self, text: str, k: int) -> tuple[str, ...]:
        problem = self._vector_problem()
        if problem:
            # Say so and stop. Falling back to keyword search here would put documents in a
            # pool under the wrong retriever's name.
            raise RetrieverSkipped(problem)
        if not self._corpus:
            raise AdapterError("the PatentFlow adapter was given no corpus to search")
        if self._encoder is None:
            self._encoder = BgeEncoder()
        encoder = self._encoder
        if self._vectors is None:
            doc_of, texts = dense.passage_rows(self._corpus)
            # Everything the vectors depend on. The cache folder is named after a hash of
            # these facts, so vectors of another corpus or another model cannot be picked up.
            facts = {"corpus_sha256": dense.corpus_checksum(self._corpus), **encoder.facts}
            matrix, self.vectors_built = dense.load_or_build(
                self._dense_cache, facts, texts, lambda batch: encoder.encode(batch, query=False)
            )
            self._vectors = (matrix, doc_of)
        matrix, doc_of = self._vectors
        ranked = dense.rank_documents(
            matrix,
            doc_of,
            [d.doc_id for d in self._corpus],
            encoder.encode([text], query=True)[0],
            k,
        )
        return tuple(doc_id for doc_id, _ in ranked)

    # ------------------------------------------------------------------ planned search terms
    def plan_for(self, question: QuestionItem) -> dict[str, Any]:
        """The recorded plan of one question; written first if allowed and a model is there.

        Raises `RetrieverSkipped` with the reason when there is no usable plan and none can be
        written. A plan is usable when it was recorded for exactly this wording of the question.
        """
        if self._dataset is None:
            raise RetrieverSkipped(
                "skipped: the adapter was not told the dataset folder, so it has no recorded plan"
            )
        relative = f"{PLANS_DIR}/{question.item_id}.json"
        path = self._dataset / relative
        wanted = question_hash(question.question)
        why = "no plan is recorded for this question"
        if path.is_file():
            plan = json.loads(path.read_text(encoding="utf-8"))
            if plan.get("question_sha256") != wanted:
                why = "the recorded plan is for another wording of this question"
            elif not plan.get("is_result") and not self._allow_mock_plans:
                why = "the recorded plan was written by the mock model, which is only a stand-in"
            elif not plan.get("search_terms"):
                why = "the recorded plan holds no search term"
            else:
                return plan

        settings = self._settings or get_settings()
        mock = settings.llm_backend == "mock"
        if not self._may_write:
            raise RetrieverSkipped(f"skipped: {why} (plans are only written by build-pools)")
        if mock and not self._allow_mock_plans:
            raise RetrieverSkipped(
                f"skipped: {why}, and no language model is configured to write one "
                "(PATENTFLOW_LLM_BACKEND is 'mock'; load the local model and set it to "
                "'openai_compatible')"
            )

        # Run PatentFlow's own plan stage and nothing after it (until=Stage.plan).
        self._index()
        assert self._provider is not None
        llm = get_llm(settings)
        orchestrator = ResearchOrchestrator(settings, self._provider, llm, RunStore(":memory:"))
        run = orchestrator.execute(
            orchestrator.create(ResearchRequest(question=question.question)), until=Stage.plan
        )
        if run.plan is None:
            # The model is down, or it answered with something that is not a plan.
            raise RetrieverSkipped(f"skipped: {why}, and the plan stage failed: {run.error}")
        plan = {
            "schema": PLAN_SCHEMA,
            "question_id": question.item_id,
            "question_sha256": wanted,
            "model": "mock (no language model)" if mock else run.llm_model,
            "backend": run.llm_backend,
            "temperature": settings.llm_temperature,
            "prompts_sha256": hashlib.sha256(inspect.getsource(prompts).encode()).hexdigest(),
            # False = written by the mock: fit for testing the plumbing, never for a real pool.
            "is_result": not mock,
            "search_terms": list(run.plan.search_terms),
            "required_terms": list(run.plan.required_terms),
            "concepts": list(run.plan.concepts),
            "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        self._written.append(relative)
        return plan

    # ------------------------------------------------------------------ (b) support judge
    def judge_support(self, item: SupportItem) -> SupportVerdict:
        documents: dict[str, PatentDocument] = {}
        if item.passage_text is not None:
            documents[item.doc_id] = PatentDocument(
                publication_number=item.doc_id,
                title="",
                provider="evalbench_item",
                passages=[
                    Passage(
                        passage_id=item.passage_id,
                        publication_number=item.doc_id,
                        section="description",
                        text=item.passage_text,
                    )
                ],
            )
        # `model_construct` builds the object WITHOUT PatentFlow's length limits (a statement of
        # at most 600 characters, a quote of at most 2000). Those limits guard what a model may
        # emit; a benchmark item is judged as it stands, whatever its length.
        fact = ExtractedFact.model_construct(
            fact_id=item.item_id,
            publication_number=item.doc_id,
            passage_id=item.passage_id,
            category=FactCategory.other,
            statement=item.statement,
            quote=item.quote,
            value=None,
            unit=None,
            extractor="evalbench",
        )
        settings = self._settings or get_settings()
        if settings.engine_retrieval == "on":
            # PatentFlow on the ProofLayer engine: the fact goes through the bridge (engine
            # Claim, engine RuleVerifier) and comes back as a Verification. A store in
            # memory: judging an item must not leave anything on the disk.
            verification = EngineBridge().check_fact(fact, documents)
        else:
            verification = check_fact(fact, documents)
        failed = [c.name for c in verification.checks if not c.passed]
        return SupportVerdict(
            item_id=item.item_id,
            label=SupportLabel(verification.status.value),
            detail=("failed: " + ", ".join(failed)) if failed else "all checks passed",
        )

    # ------------------------------------------------------------------ the model, for a manifest
    def model_facts(self) -> dict[str, str | int | float | bool | None]:
        settings = self._settings or get_settings()
        mock = settings.llm_backend == "mock"
        # "Local" is decided from the address the model is served at. A model on this machine
        # costs no API charge; it still costs electricity and hardware, which nobody measured.
        host = urlparse(settings.llm_base_url).hostname or ""
        return {
            "model": "mock (no language model)" if mock else settings.llm_model,
            "backend": settings.llm_backend,
            "temperature": settings.llm_temperature,
            "verifier_version": VERIFIER_VERSION,
            "prompt_hash": hashlib.sha256(inspect.getsource(prompts).encode()).hexdigest(),
            "runs_locally": mock or host in {"localhost", "127.0.0.1", "::1"},
            # The mock tests the plumbing. Its output is never a result.
            "is_result": not mock,
        }

    def run_settings(self) -> dict[str, str | int | float | bool | None]:
        # Read from the same settings object the pipeline uses, so what is written down is
        # what ran. These are the ones set by hand for a real model (see docs/history/LIVE-RUN-CHECK.md).
        settings = self._settings or get_settings()
        return {
            "max_documents": settings.max_documents,
            "passages_per_document": settings.passages_per_document,
            "llm_max_tokens": settings.llm_max_tokens,
            "llm_context_length": settings.llm_context_length,
            # How long one model call may take. Too short, and a slow moment on a shared
            # graphics card turns into a failed question, so it is part of the record.
            "llm_timeout_s": settings.llm_timeout_s,
            "llm_structured_output": settings.llm_structured_output,
            "llm_json_retries": settings.llm_json_retries,
            "stage_max_retries": settings.stage_max_retries,
            "max_llm_calls": settings.max_llm_calls,
            "max_steps": settings.max_steps,
            # Build step 15: which path ran. "off" is PatentFlow's own code.
            "engine_retrieval": settings.engine_retrieval,
            "engine_llm": settings.engine_llm,
        }

    # ------------------------------------------------------------------ (c) full question
    def run_question(self, question: QuestionItem) -> QuestionRun:
        """Run the whole PatentFlow pipeline on one question, over the dataset corpus.

        The model comes from PatentFlow's own settings (PATENTFLOW_LLM_BACKEND and friends).
        With the built-in `mock` backend this tests the plumbing only: a mock run is never a
        result, and its token counts are reported as None because nothing was measured.
        """
        settings = self._settings or get_settings()
        self._index()  # make sure the provider exists
        assert self._provider is not None
        llm = get_llm(settings)
        orchestrator = ResearchOrchestrator(settings, self._provider, llm, RunStore(":memory:"))

        started = time.perf_counter()
        run = orchestrator.execute(orchestrator.create(ResearchRequest(question=question.question)))
        latency = time.perf_counter() - started

        reported = set(run.report_fact_ids())
        claims = []
        for fact in run.facts:
            verification = run.verifications.get(fact.fact_id)
            claims.append(
                CitedClaim(
                    statement=fact.statement,
                    quote=fact.quote,
                    doc_id=fact.publication_number,
                    passage_id=fact.passage_id,
                    verdict=SupportLabel(verification.status.value) if verification else None,
                    reported=fact.fact_id in reported,
                )
            )
        # The pipeline writes an event with a duration each time a stage attempt ends. A stage
        # that was tried twice counts twice here: the question waited for both attempts.
        stage_s: dict[str, float] = {}
        for event in run.events:
            if event.duration_ms is not None:
                name = event.stage.value
                stage_s[name] = round(stage_s.get(name, 0.0) + event.duration_ms / 1000, 3)
        measured = run.llm_backend != "mock"
        return QuestionRun(
            question_id=question.item_id,
            claims=tuple(claims),
            retrieved_doc_ids=tuple(d.publication_number for d in run.documents),
            latency_s=latency,
            stage_latency_s=stage_s,
            prompt_tokens=run.budget.prompt_tokens if measured else None,
            completion_tokens=run.budget.completion_tokens if measured else None,
            model=run.llm_model,
            details={
                "status": run.status.value,
                "error": run.error,
                "llm_backend": run.llm_backend,
                "llm_calls": run.budget.llm_calls,
                "temperature": settings.llm_temperature,
                "verifier_version": VERIFIER_VERSION,
                # A change to any prompt changes this hash, so two runs can be told apart.
                "prompts_sha256": hashlib.sha256(inspect.getsource(prompts).encode()).hexdigest(),
                "is_result": measured,
            },
        )
