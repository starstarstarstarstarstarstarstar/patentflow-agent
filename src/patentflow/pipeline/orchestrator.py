"""Bounded, observable research workflow: an explicit state machine, not an agent loop.

plan -> retrieve -> extract -> verify -> synthesize -> (human review) -> approve -> export

Each stage is a plain function of the run, retried at most `stage_max_retries` times on
retryable errors, and every attempt is logged. The run is saved after each stage, so a failed
or interrupted run resumes from the first incomplete stage.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from pydantic import ValidationError

from patentflow.config import Settings
from patentflow.engine_bridge import EngineBridge
from patentflow.llm.base import LLMClient, LLMError
from patentflow.llm.prompts import (
    ExtractOutput,
    JudgeOutput,
    PlanOutput,
    ProsecutionOutput,
    extract_prompt,
    judge_prompt,
    plan_prompt,
    prosecution_prompt,
)
from patentflow.pipeline.synthesis import synthesize
from patentflow.pipeline.verification import (
    PROSECUTION_LABEL_WORDS,
    apply_judge,
    check_fact,
    normalize,
)
from patentflow.providers.base import PatentProvider
from patentflow.providers.http import ProviderError
from patentflow.retrieval.index import CorpusIndex
from patentflow.schemas import (
    ExtractedFact,
    PatentDocument,
    ResearchPlan,
    ResearchRequest,
    ResearchRun,
    RunStatus,
    SearchQuery,
    Stage,
    StageEvent,
    SupportStatus,
    content_fact_id,
)
from patentflow.storage.db import RunStore

log = logging.getLogger(__name__)

PIPELINE: list[tuple[Stage, RunStatus]] = [
    (Stage.plan, RunStatus.planning),
    (Stage.retrieve, RunStatus.retrieving),
    (Stage.extract, RunStatus.extracting),
    (Stage.verify, RunStatus.verifying),
    (Stage.synthesize, RunStatus.synthesizing),
]
EXTRACTION_CUES = [
    "°C",
    "mAh/g",
    "wt %",
    "comprising",
    "temperature",
    "capacity",
    "heated",
    "calcination",
    "particle",
    "electrode",
    "material",
    "atmosphere",
]


class BudgetExceeded(RuntimeError):
    pass


class StageFailed(RuntimeError):
    pass


class ResearchOrchestrator:
    def __init__(
        self,
        settings: Settings,
        provider: PatentProvider,
        llm: LLMClient,
        store: RunStore,
        sleep: Callable[[float], None] = time.sleep,
        engine: EngineBridge | None = None,
    ):
        self.s = settings
        # The ProofLayer engine, used only when PATENTFLOW_ENGINE_RETRIEVAL is "on". A caller
        # may hand one in (a test, the benchmark); otherwise it is made on first use, with
        # its store in the file named by `engine_store_path`.
        self._engine = engine
        self.provider = provider
        self.llm = llm
        self.store = store
        self._sleep = sleep
        self.stages: dict[Stage, Callable[[ResearchRun], None]] = {
            Stage.plan: self.stage_plan,
            Stage.retrieve: self.stage_retrieve,
            Stage.extract: self.stage_extract,
            Stage.verify: self.stage_verify,
            Stage.synthesize: self.stage_synthesize,
        }

    # ------------------------------------------------------------------ the engine
    @property
    def engine_on(self) -> bool:
        return self.s.engine_retrieval == "on"

    @property
    def engine(self) -> EngineBridge:
        if self._engine is None:
            self._engine = EngineBridge.at(self.s.engine_store_path)
        return self._engine

    # ------------------------------------------------------------------ control
    def create(self, request: ResearchRequest) -> ResearchRun:
        run = ResearchRun(
            request=request,
            provider=self.provider.name,
            llm_backend=self.llm.name,
            llm_model=self.llm.model,
            is_offline_fixture=self.provider.is_offline_fixture,
        )
        if self.provider.is_offline_fixture:
            run.warnings.append("This run uses the OFFLINE FIXTURE corpus, not a live search.")
        self.store.save(run)
        return run

    def execute(self, run: ResearchRun, until: Stage = Stage.synthesize) -> ResearchRun:
        if run.status in (RunStatus.approved,):
            return run
        run.error = None
        for stage, status in PIPELINE:
            if stage in run.completed_stages:
                continue
            run.status = status
            self.store.save(run)
            ok = self._run_stage(run, stage)
            if not ok:
                run.status = RunStatus.failed
                self.store.save(run)
                return run
            run.completed_stages.append(stage)
            self.store.save(run)
            if stage == until:
                break
        if Stage.synthesize in run.completed_stages:
            run.status = RunStatus.awaiting_review
        self.store.save(run)
        return run

    def _event(self, run: ResearchRun, ev: StageEvent) -> None:
        run.events.append(ev)
        self.store.log_event(run.run_id, ev)

    def _run_stage(self, run: ResearchRun, stage: Stage) -> bool:
        attempts = self.s.stage_max_retries + 1
        for attempt in range(1, attempts + 1):
            if run.budget.steps >= self.s.max_steps:
                self._event(
                    run,
                    StageEvent(
                        stage=stage,
                        status="failed",
                        attempt=attempt,
                        message="step budget exhausted",
                    ),
                )
                run.error = f"step budget ({self.s.max_steps}) exhausted at {stage.value}"
                return False
            run.budget.steps += 1
            t0 = time.monotonic()
            self._event(run, StageEvent(stage=stage, status="started", attempt=attempt))
            try:
                self.stages[stage](run)
            except (ProviderError, LLMError) as e:
                ms = int((time.monotonic() - t0) * 1000)
                retryable = getattr(e, "retryable", False) and attempt < attempts
                self._event(
                    run,
                    StageEvent(
                        stage=stage,
                        status="retry" if retryable else "failed",
                        attempt=attempt,
                        message=str(e)[:500],
                        duration_ms=ms,
                    ),
                )
                if retryable:
                    self._sleep(min(2**attempt, 15))
                    continue
                run.error = f"{stage.value} failed: {e}"
                return False
            except (BudgetExceeded, StageFailed) as e:
                self._event(
                    run,
                    StageEvent(stage=stage, status="failed", attempt=attempt, message=str(e)[:500]),
                )
                run.error = f"{stage.value} failed: {e}"
                return False
            finally:
                self._sync_usage(run)
            ms = int((time.monotonic() - t0) * 1000)
            self._event(
                run,
                StageEvent(
                    stage=stage,
                    status="succeeded",
                    attempt=attempt,
                    duration_ms=ms,
                    message=self._summary(run, stage),
                ),
            )
            return True
        return False

    def _sync_usage(self, run: ResearchRun) -> None:
        run.budget.llm_calls = self.llm.calls
        run.budget.prompt_tokens = self.llm.prompt_tokens
        run.budget.completion_tokens = self.llm.completion_tokens
        run.budget.cache_hits = getattr(self.llm, "cache_hits", 0)
        run.budget.cache_misses = getattr(self.llm, "cache_misses", 0)

    def _llm_guard(self) -> None:
        if self.llm.calls >= self.s.max_llm_calls:
            raise BudgetExceeded(f"model call budget ({self.s.max_llm_calls}) exhausted")

    @staticmethod
    def _summary(run: ResearchRun, stage: Stage) -> str:
        if stage == Stage.plan and run.plan:
            return f"{len(run.plan.search_terms)} search terms"
        if stage == Stage.retrieve:
            return f"{len(run.documents)} documents"
        if stage == Stage.extract:
            return f"{len(run.facts)} facts"
        if stage == Stage.verify:
            n = sum(1 for v in run.verifications.values() if v.status == SupportStatus.supported)
            return f"{n}/{len(run.verifications)} supported"
        if stage == Stage.synthesize and run.synthesis:
            return f"{len(run.synthesis.themes)} themes"
        return ""

    # ------------------------------------------------------------------ stages
    def stage_plan(self, run: ResearchRun) -> None:
        req = run.request
        self._llm_guard()
        system, user = plan_prompt(
            req.question,
            req.date_from.isoformat() if req.date_from else None,
            req.date_to.isoformat() if req.date_to else None,
        )
        out = self.llm.complete_json(system, user, PlanOutput, retries=self.s.llm_json_retries)
        targets = [
            t
            for t in out.extraction_targets
            if t in {"material", "composition", "process", "condition", "performance", "structure"}
        ] or ["material", "composition", "process", "condition", "performance", "structure"]
        run.plan = ResearchPlan(
            objective=out.objective or req.question,
            concepts=out.concepts,
            search_terms=out.search_terms,
            required_terms=out.required_terms[:2],
            synonyms=out.synonyms,
            extraction_targets=targets,
            date_from=req.date_from,
            date_to=req.date_to,
            rationale=out.rationale,
        )

    def stage_retrieve(self, run: ResearchRun) -> None:
        """Search on any term, then gate relevance on the plan's required terms.

        Documents that contain a required term rank first. Documents that lack it but match
        at least two distinct search terms are kept and flagged (excerpt-only text often omits
        words such as 'sodium'). Anything else is dropped.
        """
        assert run.plan is not None
        plan = run.plan
        limit = min(run.request.max_documents, self.s.max_documents)
        q = SearchQuery(
            any_terms=plan.search_terms,
            date_from=plan.date_from,
            date_to=plan.date_to,
            limit=min(200, limit * 4),
        )
        res = self.provider.search(q)
        run.is_offline_fixture = res.is_offline_fixture
        for w in res.warnings:
            if w not in run.warnings:
                run.warnings.append(w)
        strong, weak = [], []
        for d in res.documents:
            text = normalize(d.title + " " + " ".join(p.text for p in d.passages))
            has_required = all(normalize(t) in text for t in plan.required_terms)
            matched = {t.lower() for t in plan.search_terms if normalize(t) in text}
            if has_required:
                strong.append(d)
            elif len(matched) >= 2:
                weak.append(d)
                run.warnings.append(
                    f"{d.publication_number}: available text does not mention "
                    f"{', '.join(plan.required_terms)}; kept because it matches "
                    f"{', '.join(sorted(matched))}. Check relevance."
                )
        docs = (strong + weak)[:limit]
        if not docs:
            raise StageFailed(
                "the provider returned no relevant documents for this plan; "
                "broaden the question or date range"
            )
        run.documents = [self._select_passages(d, plan.search_terms) for d in docs]
        if self.engine_on:
            # Engine path: each kept document is saved in the engine store, one chunk per
            # passage, so a quote found later has an exact place (page and characters).
            for d in run.documents:
                if any(p.text for p in d.passages):
                    self.engine.add(d)

    def _select_passages(self, doc: PatentDocument, terms: list[str]) -> PatentDocument:
        cap = self.s.passages_per_document
        if len(doc.passages) <= cap:
            return doc
        keep = [p for p in doc.passages if p.section in ("abstract", "title")]
        keep += [p for p in doc.passages if p.section == "claims"][:10]
        if self.engine_on:
            # Engine path: the engine's keyword retriever ranks this document's passages.
            ranked = EngineBridge.rank_passages(doc, terms + EXTRACTION_CUES, cap * 2)
        else:
            idx = CorpusIndex()
            idx.add(doc)
            ranked = idx.rank_passages(doc.publication_number, terms + EXTRACTION_CUES, cap * 2)
        by_id = {p.passage_id: p for p in doc.passages}
        for pid in ranked:
            if len(keep) >= cap:
                break
            if by_id[pid] not in keep:
                keep.append(by_id[pid])
        order = {p.passage_id: i for i, p in enumerate(doc.passages)}
        keep.sort(key=lambda p: order[p.passage_id])
        return doc.model_copy(update={"passages": keep})

    def stage_extract(self, run: ResearchRun) -> None:
        assert run.plan is not None
        run.facts = []
        budget_chars = max(2000, int(self.s.llm_context_length * 2.0))
        jobs = [
            (doc, batch)
            for doc in run.documents
            if doc.passages
            for batch in _batches(doc.passages, budget_chars)
        ]
        workers = min(self.s.extract_concurrency, len(jobs))
        if workers <= 1:
            for doc, batch in jobs:
                self._apply_extracted(run, doc, self._extract_batch(run, doc, batch, budget_chars))
            return
        # PATENTFLOW_EXTRACT_CONCURRENCY > 1: the batches are sent at once, and their results
        # are merged in the order the sequential loop above would have merged them, so the
        # facts, their order and the warnings come out as they would one after another, for
        # the same replies. (The replies themselves may differ: a server that batches
        # concurrent requests does not always give the same text; BENCHMARK-SPEED.md.)
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="extract") as ex:
            futures = [
                ex.submit(self._extract_batch, run, doc, batch, budget_chars) for doc, batch in jobs
            ]
            # .result() re-raises a worker's error here, as the sequential loop would.
            for (doc, _), fut in zip(jobs, futures, strict=True):
                self._apply_extracted(run, doc, fut.result())

    def _extract_batch(
        self, run: ResearchRun, doc: PatentDocument, batch: list, budget_chars: int
    ) -> list[tuple[str, object]]:
        """Extract facts from one batch of passages; on a bad reply, split the batch and retry.

        Dense text (chemical names, alloy tables) can overflow the context window or make the
        model run to its token limit mid-answer. Halving the batch fixes both. A single passage
        that still fails is skipped with a warning: one passage must not fail the whole run.
        A server that is down is not handled here and still fails the stage.

        Returns what the batch produced, in order, as ("facts", model output) and
        ("warning", text) items; `_apply_extracted` adds them to the run. Nothing on `run` is
        changed here, so batches can run in threads.
        """
        assert run.plan is not None
        self._llm_guard()
        payload = [
            # Text sent to the model is capped; the verifier still checks quotes against the
            # full passage.
            {"passage_id": p.passage_id, "section": p.section, "text": p.text[:budget_chars]}
            for p in batch
        ]
        if run.kind == "prosecution":
            schema: type = ProsecutionOutput
            system, user = prosecution_prompt(
                run.request.question, doc.publication_number, doc.title, payload
            )
        else:
            schema = ExtractOutput
            system, user = extract_prompt(
                run.request.question,
                doc.publication_number,
                doc.title,
                payload,
                run.plan.extraction_targets,
            )
        retries = self.s.llm_json_retries if len(batch) == 1 else min(1, self.s.llm_json_retries)
        try:
            out = self.llm.complete_json(system, user, schema, retries=retries)
        except LLMError as e:
            if e.kind not in ("output", "context"):
                raise
            if len(batch) > 1:
                mid = len(batch) // 2
                log.warning(
                    "extract batch of %d passages from %s failed (%s); splitting",
                    len(batch),
                    doc.publication_number,
                    e.kind,
                )
                return self._extract_batch(
                    run, doc, batch[:mid], budget_chars
                ) + self._extract_batch(run, doc, batch[mid:], budget_chars)
            return [
                (
                    "warning",
                    f"{doc.publication_number}: no facts extracted from passage "
                    f"{batch[0].passage_id} (model reply unusable: {e.kind})",
                )
            ]
        return [("facts", out)]

    def _apply_extracted(
        self, run: ResearchRun, doc: PatentDocument, results: list[tuple[str, object]]
    ) -> None:
        for kind, value in results:
            if kind == "warning":
                run.warnings.append(value)
            else:
                self._add_facts(run, doc, value)

    def _add_facts(self, run: ResearchRun, doc: PatentDocument, out) -> None:
        seen = {_fact_key(f.passage_id, f.statement) for f in run.facts}
        for item in out.facts:
            key = _fact_key(item.passage_id, item.statement)
            if key in seen:
                continue
            seen.add(key)
            try:
                fact = ExtractedFact(
                    fact_id=content_fact_id(
                        doc.publication_number, item.passage_id, item.statement
                    ),
                    publication_number=doc.publication_number,
                    passage_id=item.passage_id,
                    category=item.category,
                    statement=item.statement,
                    quote=item.quote,
                    value=getattr(item, "value", None),
                    unit=getattr(item, "unit", None),
                    extractor=self.llm.name,
                )
            except ValidationError as e:
                # One malformed model item must not fail the whole run.
                log.warning("dropped extracted item from %s: %s", doc.publication_number, e)
                run.warnings.append(
                    f"{doc.publication_number}: dropped one extracted fact that failed "
                    f"validation ({e.errors()[0].get('msg', 'invalid')})"
                )
                continue
            run.facts.append(fact)

    def stage_verify(self, run: ResearchRun) -> None:
        docs = {d.publication_number: d for d in run.documents}
        run.verifications = {}
        labels = PROSECUTION_LABEL_WORDS if run.kind == "prosecution" else frozenset()
        for f in run.facts:
            if self.engine_on:
                # Engine path: fact -> engine Claim -> RuleVerifier -> Verification. The
                # rules are the same code `check_fact` calls, so the verdict is the same.
                v = self.engine.check_fact(f, docs, extra_label_words=labels)
            else:
                v = check_fact(f, docs, extra_label_words=labels)
            if (
                self.s.use_model_judge
                and self.llm.name != "mock"
                and v.status == SupportStatus.supported
            ):
                self._llm_guard()
                passage = docs[f.publication_number].passage(f.passage_id)
                system, user = judge_prompt(f.statement, f.quote, passage.text if passage else "")
                try:
                    j = self.llm.complete_json(system, user, JudgeOutput, retries=1)
                    v = apply_judge(v, j.verdict, j.reason, self.llm.model)
                except LLMError as e:
                    v.warnings.append(f"model judge unavailable: {e}")
            run.verifications[f.fact_id] = v

    def stage_synthesize(self, run: ResearchRun) -> None:
        self._llm_guard()
        run.synthesis = synthesize(run, self.llm, retries=self.s.llm_json_retries)


def _fact_key(passage_id: str, statement: str) -> tuple[str, str]:
    # Must match content_fact_id's normalisation: equal keys <=> equal IDs.
    return passage_id, statement.lower()


def _batches(passages: list, budget_chars: int):
    batch, size = [], 0
    for p in passages:
        if batch and size + len(p.text) > budget_chars:
            yield batch
            batch, size = [], 0
        batch.append(p)
        size += len(p.text)
    if batch:
        yield batch
