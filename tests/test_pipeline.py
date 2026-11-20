from collections import Counter

import pytest
from conftest import QUESTION

from patentflow.llm.mock import MockLLM
from patentflow.pipeline.orchestrator import ResearchOrchestrator
from patentflow.pipeline.review import ReviewError
from patentflow.providers.http import ProviderError
from patentflow.providers.offline import OfflineFixtureProvider
from patentflow.reports.render import DISCLAIMER, EXPORTERS, build_report, to_markdown
from patentflow.schemas import ResearchRequest, ReviewDecision, RunStatus, Stage, SupportStatus


def test_end_to_end_offline(completed_run):
    run = completed_run
    assert run.status == RunStatus.awaiting_review
    assert run.is_offline_fixture
    assert len(run.documents) >= 5 and len(run.facts) >= 10
    assert set(run.completed_stages) == {
        Stage.plan,
        Stage.retrieve,
        Stage.extract,
        Stage.verify,
        Stage.synthesize,
    }
    pubs = {d.publication_number for d in run.documents}
    for f in run.facts:  # every fact cites a retrieved passage, verbatim
        assert f.publication_number in pubs
        p = run.document(f.publication_number).passage(f.passage_id)
        assert p is not None
    assert all(v.status == SupportStatus.supported for v in run.verifications.values())
    assert run.synthesis and run.synthesis.themes
    for t in run.synthesis.themes:
        assert t.summary, f"theme {t.theme} lost its summary"
        for s in t.summary:
            assert s.fact_ids and set(s.fact_ids) <= set(t.fact_ids)
    assert any("US9742027B2" in m for m in run.synthesis.missing_information)


class FlakyProvider(OfflineFixtureProvider):
    def __init__(self, path, fails, retryable=True):
        super().__init__(path)
        self.fails, self.retryable = fails, retryable

    def search(self, query):
        if self.fails:
            self.fails -= 1
            raise ProviderError("temporary outage", retryable=self.retryable)
        return super().search(query)


def _orch(service, provider, **kw):
    s = service.settings.model_copy(update=kw)
    return ResearchOrchestrator(s, provider, MockLLM(), service.store, sleep=lambda x: None)


def test_retry_then_success(service):
    prov = FlakyProvider(service.settings.offline_corpus, fails=2)
    o = _orch(service, prov)
    run = o.execute(o.create(ResearchRequest(question=QUESTION)))
    assert run.status == RunStatus.awaiting_review
    statuses = Counter(e.status for e in run.events if e.stage == Stage.retrieve)
    assert statuses["retry"] == 2 and statuses["succeeded"] == 1


def test_failure_is_persisted_and_resumable(service):
    prov = FlakyProvider(service.settings.offline_corpus, fails=1, retryable=False)
    o = _orch(service, prov)
    run = o.execute(o.create(ResearchRequest(question=QUESTION)))
    assert run.status == RunStatus.failed and "retrieve failed" in run.error
    stored = service.store.get(run.run_id)
    assert stored.status == RunStatus.failed and stored.completed_stages == [Stage.plan]
    run = o.execute(stored)  # provider recovered; plan is not re-run
    assert run.status == RunStatus.awaiting_review
    assert sum(1 for e in run.events if e.stage == Stage.plan and e.status == "started") == 1


def test_step_and_model_budgets(service):
    prov = OfflineFixtureProvider(service.settings.offline_corpus)
    o = _orch(service, prov, max_steps=2)
    run = o.execute(o.create(ResearchRequest(question=QUESTION)))
    assert run.status == RunStatus.failed and "step budget" in run.error
    o = _orch(service, prov, max_llm_calls=2)
    run = o.execute(o.create(ResearchRequest(question=QUESTION)))
    assert run.status == RunStatus.failed and "model call budget" in run.error


def test_no_relevant_documents_fails_clearly(service):
    prov = OfflineFixtureProvider(service.settings.offline_corpus)
    o = _orch(service, prov)
    run = o.execute(
        o.create(
            ResearchRequest(question="What lawn mower blade sharpening methods are disclosed?")
        )
    )
    assert run.status == RunStatus.failed
    assert run.documents == [] and run.facts == []


def test_review_edit_is_reverified_and_approval_gates(service, completed_run):
    run = completed_run
    f1, f2, f3 = run.facts[:3]
    service.review(run.run_id, f1.fact_id, ReviewDecision.excluded, note="not relevant")
    bad = service.review(
        run.run_id, f2.fact_id, ReviewDecision.edited, "Material: lithium cobalt oxide at 4000 °C"
    )
    assert bad.verifications[f2.fact_id].status == SupportStatus.unsupported
    run = service.review(run.run_id, f3.fact_id, ReviewDecision.accepted)
    ids = run.report_fact_ids()
    assert f1.fact_id not in ids and f2.fact_id not in ids and f3.fact_id in ids
    with pytest.raises(ReviewError, match="pending"):
        service.approve(run.run_id, require_all_reviewed=True)
    run = service.approve(run.run_id)
    assert run.status == RunStatus.approved and run.approved_at
    with pytest.raises(ReviewError):
        service.review(run.run_id, f3.fact_id, ReviewDecision.excluded)
    md = to_markdown(run)
    findings = md.split("## 4.")[1].split("## 5.")[0]
    assert "lithium cobalt oxide" not in findings  # only listed as a flagged statement
    assert "lithium cobalt oxide" in md.split("## 4.")[1].split("## 5.", 1)[1]
    assert "Approved by reviewer" in md


def test_report_sections_and_exports(completed_run):
    run = completed_run
    md = to_markdown(run)
    for n in range(1, 11):
        assert f"## {n}." in md
    assert "DRAFT" in md and DISCLAIMER[:40] in md and "OFFLINE FIXTURE" in md
    rep = build_report(run)
    refs = {c["ref"] for c in rep["citations"]}
    for t in rep["themes"]:
        for f in t["facts"]:
            assert f["ref"] in refs
    for fmt, (_media, fn) in EXPORTERS.items():
        out = fn(run)
        assert out and isinstance(out, str), fmt
    assert (
        EXPORTERS["csv"][1](run).splitlines()[0].startswith("fact_id,publication_number,passage_id")
    )


def test_themes_come_from_the_plan_not_a_battery_list():
    """Thin-film facts must be grouped by the question's own concepts (2026-11-18 live run bug)."""
    from patentflow.pipeline.synthesis import assign_themes
    from patentflow.schemas import ExtractedFact, FactCategory, PatentDocument, ResearchPlan

    doc = PatentDocument(publication_number="US1", title="METHOD TO CREATE AIR GAPS", provider="t")
    plan = ResearchPlan(
        objective="thin films",
        search_terms=["ald"],
        synonyms={
            "precursor": ["reactant", "source material"],
            "deposition method": ["atomic layer deposition", "ald"],
            "semiconductor substrate": ["substrate"],
        },
    )

    def fact(q, cat):
        return ExtractedFact(
            publication_number="US1", passage_id="p", category=cat, statement=q, quote=q
        )

    facts = [
        fact("SnO2 is deposited by ALD on the substrate at 50 C.", FactCategory.process),
        fact("Tin oxide by atomic layer deposition on the substrate.", FactCategory.process),
        fact("The reactant is H2O2, fed onto the substrate.", FactCategory.composition),
        fact("A precursor such as TDMASn is used on the substrate.", FactCategory.material),
        fact("The substrate oxide is annealed at 300 C.", FactCategory.condition),
    ]
    themes = assign_themes(facts, {"US1": doc}, plan)
    by_id = {f.fact_id: i for i, f in enumerate(facts)}
    got = {name: sorted(by_id[i] for i in ids) for name, ids in themes.items()}
    assert got["Deposition method"] == [0, 1]
    assert got["Precursor"] == [2, 3]
    assert "Semiconductor substrate" not in got  # matches every fact: not a useful heading
    assert got["Processes and methods"] == [0, 1]
    assert got["Materials and compositions"] == [2, 3]
    assert got["Process conditions"] == [4]
    # "oxide" in facts 0, 1, 4 used to file them under a battery heading
    assert not any("anode" in n.lower() for n in got)
    # ALD must match as a word only, not inside another word
    assert by_id[facts[4].fact_id] not in got["Deposition method"]


class ChokesOnBigBatches(MockLLM):
    """Mock model that cannot answer an extract prompt holding more than one passage."""

    def __init__(self, mode: str, poison: str | None = None):
        super().__init__()
        self.mode, self.poison = mode, poison

    def _complete(self, system, user, *, max_tokens=None, temperature=None, json_schema=None):
        from patentflow.llm.base import LLMError, LLMResponse
        from patentflow.llm.prompts import payload_of, task_of

        if task_of(system) == "extract":
            passages = payload_of(user)["passages"]
            if self.mode == "down":
                raise LLMError("cannot reach model server: refused", kind="transport")
            poisoned = self.poison and any(p["passage_id"] == self.poison for p in passages)
            if len(passages) > 1 or poisoned:
                if self.mode == "context":
                    raise LLMError("model server HTTP 400: context length", kind="context")
                return LLMResponse(text="Thinking Process: 1. Analyze the request")
        return super()._complete(system, user, max_tokens=max_tokens, json_schema=json_schema)


@pytest.mark.parametrize("mode", ["context", "output"])
def test_extract_splits_a_batch_the_model_cannot_answer(service, completed_run, mode):
    """One oversized or unanswerable batch must not fail the run (benchmark Q09 and Q14)."""
    prov = OfflineFixtureProvider(service.settings.offline_corpus)
    poison = completed_run.facts[0].passage_id
    s = service.settings.model_copy(update={"max_llm_calls": 2000})
    o = ResearchOrchestrator(
        s, prov, ChokesOnBigBatches(mode, poison), service.store, sleep=lambda x: None
    )
    run = o.execute(o.create(ResearchRequest(question=QUESTION)))
    assert run.status == RunStatus.awaiting_review, run.error
    got = {f.passage_id for f in run.facts}
    want = {f.passage_id for f in completed_run.facts}
    assert got == want - {poison}  # every other passage was still extracted, one at a time
    assert any(poison in w and "no facts extracted" in w for w in run.warnings)


def test_extract_still_fails_when_the_model_server_is_down(service):
    prov = OfflineFixtureProvider(service.settings.offline_corpus)
    o = ResearchOrchestrator(
        service.settings, prov, ChokesOnBigBatches("down"), service.store, sleep=lambda x: None
    )
    run = o.execute(o.create(ResearchRequest(question=QUESTION)))
    assert run.status == RunStatus.failed and "extract failed" in run.error
