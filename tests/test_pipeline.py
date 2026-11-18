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
