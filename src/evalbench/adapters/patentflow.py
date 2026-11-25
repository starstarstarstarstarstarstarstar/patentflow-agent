"""The PatentFlow adapter. THE ONLY FILE in this package that may import `patentflow`.

`tests/test_evalbench_boundary.py` fails the build if any other file does. That one rule is
what keeps the harness reusable: to test another system, write another file like this one.

What the adapter exposes:

- retriever `keyword_question`: PatentFlow's own keyword index (SQLite FTS5, BM25 ranking),
  built in memory from the dataset corpus each time, searched with the question's own words.
  No model is involved, so it belongs to the reproducible tier.
- the support judge: PatentFlow's rule-based verifier (`check_fact`), again with no model.
- `run_question`: the full PatentFlow pipeline (plan, retrieve, extract, verify, summarise).
  This needs a language model and belongs to the recorded tier.

Two more retrievers are named in the plan (docs/evalbench/SPEC.md, decision 4) and are NOT
BUILT here: see `NOT_BUILT`.
"""

from __future__ import annotations

import hashlib
import inspect
import re
import time
from collections.abc import Sequence
from urllib.parse import urlparse

from evalbench.adapters.base import (
    Adapter,
    AdapterError,
    CitedClaim,
    QuestionRun,
    RankedDocs,
    SupportVerdict,
)
from evalbench.schema import CorpusDocument, QuestionItem, SupportItem, SupportLabel
from patentflow.config import Settings, get_settings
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
)
from patentflow.storage.db import RunStore

KEYWORD_QUESTION = "keyword_question"

# Named in the plan, not built. Both need something the reproducible tier must not need:
# the first needs a language model to write the search terms, the second needs an embedding
# model and a vector index of the dataset corpus.
NOT_BUILT = {
    "keyword_planned_terms": (
        "not built: needs the language model's planned search terms (local, recorded tier only)"
    ),
    "vector_search": (
        "not built: needs an embedding model and a vector index of the dataset corpus (local only)"
    ),
}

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

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings
        self._corpus: Sequence[CorpusDocument] = ()
        self._provider: UsptoBulkXmlProvider | None = None

    # ------------------------------------------------------------------ identity
    def describe(self) -> dict[str, str | int | float | bool | None]:
        return {
            "name": self.name,
            "support_judge": "patentflow.pipeline.verification.check_fact (rules, no model)",
            "verifier_version": VERIFIER_VERSION,
            "keyword_index": "SQLite FTS5, BM25, porter stemming, built in memory at run time",
        }

    # ------------------------------------------------------------------ corpus and index
    def prepare(self, corpus: Sequence[CorpusDocument]) -> None:
        # Building the index costs a few seconds, and a run that only judges support items
        # never searches. So keep the documents and build the index the first time it is used.
        self._corpus = corpus
        self._provider = None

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
    def retrievers(self) -> tuple[str, ...]:
        return (KEYWORD_QUESTION,)

    def retrievers_not_built(self) -> dict[str, str]:
        return dict(NOT_BUILT)

    def retriever_config(self, retriever: str) -> dict[str, str | int | float | bool | None]:
        if retriever != KEYWORD_QUESTION:
            return {}
        stop = hashlib.sha256(" ".join(sorted(STOP_WORDS)).encode()).hexdigest()
        return {
            "method": "any question word, BM25 over title (weight 3) and body (weight 1)",
            "stop_words_sha256": stop,
            "index": "patentflow.retrieval.index.CorpusIndex",
        }

    def retrieve(self, question: QuestionItem, retriever: str, k: int) -> RankedDocs:
        if retriever in NOT_BUILT:
            raise AdapterError(f"retriever '{retriever}' is {NOT_BUILT[retriever]}")
        if retriever != KEYWORD_QUESTION:
            raise AdapterError(f"adapter '{self.name}' has no retriever '{retriever}'")
        terms = question_terms(question.question)
        if not terms:
            return RankedDocs(question_id=question.item_id, retriever=retriever, doc_ids=())
        # any_terms = a document matches if it holds ANY of the words; BM25 then puts the
        # documents that hold the rarer words, more often, at the top.
        found = self._index().search(SearchQuery(any_terms=terms, limit=k))
        return RankedDocs(
            question_id=question.item_id,
            retriever=retriever,
            doc_ids=tuple(d.publication_number for d in found),
        )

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
        measured = run.llm_backend != "mock"
        return QuestionRun(
            question_id=question.item_id,
            claims=tuple(claims),
            retrieved_doc_ids=tuple(d.publication_number for d in run.documents),
            latency_s=latency,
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
