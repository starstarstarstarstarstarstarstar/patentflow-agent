"""Fact IDs come from fact content, so a repeat run sends the same summarize prompts.

Before 2026-11-27 each fact got a random ID (uuid4) and the summarize prompt lists facts by
ID, so the reply cache could never reuse a summarize call (docs/patentflow/BENCHMARK-SPEED.md
section 3: 11 of 17 calls reused, the 6 misses all summarize).
"""

from __future__ import annotations

import re

from conftest import QUESTION

from patentflow.llm.base import LLMResponse
from patentflow.llm.mock import MockLLM
from patentflow.llm.prompts import task_of
from patentflow.pipeline.orchestrator import ResearchOrchestrator
from patentflow.providers.offline import OfflineFixtureProvider
from patentflow.schemas import ExtractedFact, ResearchRequest, RunStatus, content_fact_id


class Recording(MockLLM):
    def __init__(self):
        super().__init__()
        self.prompts: list[tuple[str | None, str, str]] = []

    def _complete(self, system, user, *, max_tokens=None, temperature=None, json_schema=None):
        self.prompts.append((task_of(system), system, user))
        return super()._complete(system, user, max_tokens=max_tokens, json_schema=json_schema)


def _run(service, llm):
    prov = OfflineFixtureProvider(service.settings.offline_corpus)
    s = service.settings.model_copy(update={"max_llm_calls": 2000})
    o = ResearchOrchestrator(s, prov, llm, service.store, sleep=lambda x: None)
    return o.execute(o.create(ResearchRequest(question=QUESTION)))


def test_two_runs_give_the_same_fact_ids_and_the_same_summarize_prompts(service):
    a_llm, b_llm = Recording(), Recording()
    a, b = _run(service, a_llm), _run(service, b_llm)
    assert a.status == b.status == RunStatus.awaiting_review
    assert a.run_id != b.run_id  # runs are still distinct
    assert [f.fact_id for f in a.facts] == [f.fact_id for f in b.facts]
    summ_a = [p for p in a_llm.prompts if p[0] == "summarize"]
    summ_b = [p for p in b_llm.prompts if p[0] == "summarize"]
    assert summ_a, "the run made no summarize call, so this test checks nothing"
    assert summ_a == summ_b
    # Every prompt of the second run is one the first run already sent: a cache would hit all.
    assert a_llm.prompts == b_llm.prompts
    # The cited IDs in the synthesis are the run's own fact IDs.
    ids = {f.fact_id for f in a.facts}
    cited = {i for t in a.synthesis.themes for s in t.summary for i in s.fact_ids}
    assert cited and cited <= ids


def test_fact_ids_within_a_run_are_unique(service):
    run = _run(service, MockLLM())
    ids = [f.fact_id for f in run.facts]
    assert len(ids) > 1 and len(ids) == len(set(ids))
    assert all(re.fullmatch(r"F_[0-9a-f]{12}", i) for i in ids)


def test_content_id_follows_the_dedup_key():
    base = content_fact_id("US1", "US1:claims:1", "A coating of SiC.")
    assert base == content_fact_id("US1", "US1:claims:1", "a coating of sic.")  # dedup ignores case
    assert base != content_fact_id("US2", "US1:claims:1", "A coating of SiC.")
    assert base != content_fact_id("US1", "US1:claims:2", "A coating of SiC.")
    assert base != content_fact_id("US1", "US1:claims:1", "A coating of SiN.")
    # No accidental join: moving text between fields gives a different ID.
    assert content_fact_id("US1", "ab", "c") != content_fact_id("US1", "a", "bc")


def test_a_fact_made_without_an_id_still_gets_one():
    # Stored runs and other callers (evaluation, tests) build facts without an ID.
    f = ExtractedFact(
        publication_number="US1", passage_id="p", category="other", statement="abc", quote="abc"
    )
    assert re.fullmatch(r"F_[0-9a-f]{12}", f.fact_id)


def test_identical_duplicate_items_from_the_model_are_dropped_not_renamed(service):
    class Doubled(MockLLM):
        def _complete(self, system, user, *, max_tokens=None, temperature=None, json_schema=None):
            r = super()._complete(system, user, max_tokens=max_tokens, json_schema=json_schema)
            if task_of(system) != "extract":
                return r
            import json

            out = json.loads(r.text)
            for item in list(out.get("facts", [])):
                out["facts"].append({**item, "statement": item["statement"].upper()})
            return LLMResponse(text=json.dumps(out))

    plain = _run(service, MockLLM())
    doubled = _run(service, Doubled())
    assert [f.fact_id for f in doubled.facts] == [f.fact_id for f in plain.facts]
