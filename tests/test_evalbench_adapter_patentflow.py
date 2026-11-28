"""The PatentFlow adapter: the one place where the harness meets the application.

Expected values are worked out from PatentFlow's own rules (read `check_fact` in
`src/patentflow/pipeline/verification.py`) and, for the real dataset, from numbers that
earlier steps measured independently (`sampling/support_draw.json`).
"""

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest
from evalbench_dummy import tiny_corpus, tiny_items, tiny_questions

from evalbench.adapters import load_adapter
from evalbench.adapters.base import Adapter, AdapterError, RankedDocs, check_ranking
from evalbench.adapters.patentflow import (
    KEYWORD_QUESTION,
    PLANNED,
    PatentFlowAdapter,
    question_terms,
)
from evalbench.io import read_jsonl
from evalbench.schema import SupportItem

REAL = Path(__file__).resolve().parents[1] / "datasets" / "patent-chem-v1"


@pytest.fixture(scope="module")
def adapter():
    a = load_adapter("patentflow")
    a.prepare(tiny_corpus())
    return a


def test_it_is_an_adapter_and_names_the_three_planned_retrievers(adapter):
    assert isinstance(adapter, Adapter) and adapter.name == "patentflow"
    assert adapter.retrievers_planned() == PLANNED
    assert PLANNED == ("keyword_question", "keyword_planned_terms", "vector_search")
    # Every planned retriever is either runnable or listed as unavailable WITH a reason; none
    # is silently missing. (Whether vector search can run depends on the machine: see
    # tests/test_evalbench_retrievers.py for both cases.)
    assert set(adapter.retrievers()) | set(adapter.retrievers_not_built()) == set(PLANNED)
    assert KEYWORD_QUESTION in adapter.retrievers()
    assert all(why.startswith("skipped: ") for why in adapter.retrievers_not_built().values())
    with pytest.raises(AdapterError, match="no retriever 'nonsense'"):
        adapter.retrieve(tiny_questions()[0], "nonsense", 10)
    assert adapter.describe()["verifier_version"] == 8


def test_question_terms_by_hand():
    # Dropped: which, are, for, the (stop words). Kept in order, lower case, no repeats.
    assert question_terms("Which monomers are disclosed for the polyamide layer? Layer!") == [
        "monomers",
        "polyamide",
        "layer",
    ]
    # A hyphen splits a word, and the single letter left over ("m") is dropped.
    assert question_terms("Is m-phenylenediamine used at 90 C?") == ["phenylenediamine", "90"]
    assert question_terms("What is it?") == []


def test_keyword_retrieval_on_the_tiny_corpus(adapter):
    q1, q2 = tiny_questions()
    # q1 words: zeolite, membrane, calcination, conditions, given.
    #   D1 has zeolite + membrane (both in its title too) + calcined (same stem as calcination)
    #   D2 has membrane; D3 has zeolite + calcined; D4 has none of them.
    ranked = adapter.retrieve(q1, KEYWORD_QUESTION, 10)
    assert isinstance(ranked, RankedDocs) and ranked.retriever == KEYWORD_QUESTION
    assert set(ranked.doc_ids) == {"D1", "D2", "D3"}
    assert ranked.doc_ids[0] == "D1"
    assert check_ranking(ranked, {"D1", "D2", "D3", "D4"}, 10) == []
    # k is respected.
    assert adapter.retrieve(q1, KEYWORD_QUESTION, 1).doc_ids == ("D1",)
    # q2 words: electrode, catalyst, temperature. Only D3 (catalyst) and D4 (electrode) match.
    assert set(adapter.retrieve(q2, KEYWORD_QUESTION, 10).doc_ids) == {"D3", "D4"}


def test_the_same_question_always_gets_the_same_ranking():
    q1 = tiny_questions()[0]
    rankings = []
    for _ in range(2):
        fresh = PatentFlowAdapter()
        fresh.prepare(tiny_corpus())
        rankings.append(fresh.retrieve(q1, KEYWORD_QUESTION, 10).doc_ids)
    assert rankings[0] == rankings[1]


def test_check_ranking_names_what_is_wrong():
    bad = RankedDocs(question_id="q1", retriever="r", doc_ids=("D1", "D1", "D9"))
    assert check_ranking(bad, {"D1"}, 2) == [
        "r on q1: the ranking repeats a document",
        "r on q1: returned 3 documents, asked for 2",
        "r on q1: not in the corpus: D9",
    ]


def test_support_judge_cases_that_follow_from_the_verifier_rules(adapter):
    items = {i.item_id: i for i in tiny_items()}
    # s5 has no passage text: nothing exists at the cited address.
    assert adapter.judge_support(items["s5"]).label.value == "invalid_citation"
    # s4 quotes "35° C." but the passage says "25° C.": the quote is not in the passage.
    verdict = adapter.judge_support(items["s4"])
    assert verdict.label.value == "unsupported" and "quote_in_passage" in verdict.detail
    # A statement that IS its quote, with the quote in the passage, passes every check.
    same = items["s7"].model_copy(update={"statement": "for 5 minutes"})
    verdict = adapter.judge_support(same)
    assert (verdict.label.value, verdict.detail) == ("supported", "all checks passed")


def test_a_very_long_item_is_judged_not_rejected(adapter):
    # PatentFlow caps a model's statement at 600 characters. A benchmark item is not a model
    # output: it must get a verdict whatever its length.
    long_quote = "for 5 minutes"
    item = tiny_items()[6].model_copy(update={"statement": "Dried " * 150, "quote": long_quote})
    assert adapter.judge_support(item).label.value in {"supported", "partial", "unsupported"}


def load_checker_versions():
    """`benchmarks/evalbench/checker_versions.py`, loaded from its file (it is not in a package)."""
    path = REAL.parents[1] / "benchmarks" / "evalbench" / "checker_versions.py"
    spec = importlib.util.spec_from_file_location("checker_versions", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_real_items_reproduce_the_verdict_counts_measured_when_the_draw_was_made():
    """An independent check. Step 4 of the build drew 160 system outputs in four strata defined
    by the verifier: 80 accepted, 24 held as partial, 32 + 24 held as unsupported or invalid.
    The checker of that day (version 3, kept as a frozen copy), judging each item from its own
    passage text, must find the same split."""
    draw = json.loads((REAL / "sampling" / "support_draw.json").read_text("utf-8"))
    drawn = {s["name"]: s["drawn"] for s in draw["strata"]}
    assert drawn == {
        "accepted": 80,
        "held_partial": 24,
        "held_quote_found": 32,
        "held_quote_missing": 24,
    }
    assert draw["verifier_version"] == 3
    versions = load_checker_versions()
    version_3 = versions.frozen(3)
    judge = load_adapter("patentflow")
    judge.prepare([])
    then: dict[str, int] = {}
    now: dict[str, int] = {}
    for item in read_jsonl(REAL / "support_items.jsonl", SupportItem):
        if item.origin.kind == "system_output":
            label = versions.judge(version_3, item).status.value
            then[label] = then.get(label, 0) + 1
            label = judge.judge_support(item).label.value
            now[label] = now.get(label, 0) + 1
    assert then.get("supported") == 80
    assert then.get("partial") == 24
    assert then.get("unsupported", 0) + then.get("invalid_citation", 0) == 56
    # The same 160 items under the checker in use now. These three numbers are a change
    # detector, not a score. From version 3 to 4, 19 items moved to `supported` and 1 from
    # `unsupported` to `partial` (docs/evalbench/CHECKER-V4.md). From version 4 to 5 none of
    # the 160 moved (docs/evalbench/CHECKER-V5.md). From version 5 to 6, 2 moved from `partial`
    # to `supported` (benchmarks/VERIFIER-V6.md). From version 6 to 7, 10 moved from
    # `unsupported` to `supported`, each a quote joined from two pieces of its passage
    # (docs/evalbench/CHECKER-V7.md; tests/test_verification_moved.py lists them). From
    # version 7 to 8, 22 moved from `supported` to `partial` by rule A, each a statement that
    # puts words in front of its whole quote (docs/evalbench/GATE-V2.md section 2;
    # tests/test_verification_moved.py, MOVED_V8). If the checker changes again they may move.
    assert now.get("supported") == 89
    assert now.get("partial") == 38
    assert now.get("unsupported", 0) + now.get("invalid_citation", 0) == 33


def test_the_script_helper_judges_an_item_exactly_as_the_adapter_does():
    """`checker_versions.judge` rebuilds what `judge_support` builds. Give it the checker the
    adapter uses and the two must agree on every real item."""
    from patentflow.pipeline import verification

    versions = load_checker_versions()
    judge = load_adapter("patentflow")
    judge.prepare([])
    for item in read_jsonl(REAL / "support_items.jsonl", SupportItem):
        assert (
            versions.judge(verification, item).status.value == judge.judge_support(item).label.value
        ), item.item_id


def test_the_frozen_checker_is_the_file_git_has_for_version_3():
    versions = load_checker_versions()
    assert versions.frozen(3).VERIFIER_VERSION == 3
    done = subprocess.run(
        ["git", "show", "685a9c5:src/patentflow/pipeline/verification.py"],
        cwd=REAL.parents[1],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        pytest.skip("this clone does not hold commit 685a9c5 (a shallow clone has no history)")
    assert done.stdout == versions.frozen_source(3)


def test_the_frozen_checker_is_the_file_git_has_for_version_4():
    versions = load_checker_versions()
    assert versions.frozen(4).VERIFIER_VERSION == 4
    done = subprocess.run(
        ["git", "show", "8607e43:src/prooflayer/verify/rules.py"],
        cwd=REAL.parents[1],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        pytest.skip("this clone does not hold commit 8607e43 (a shallow clone has no history)")
    assert done.stdout == versions.frozen_source(4)


def test_searching_with_no_corpus_is_an_error_not_an_empty_answer():
    empty = PatentFlowAdapter()
    empty.prepare([])
    with pytest.raises(AdapterError, match="no corpus"):
        empty.retrieve(tiny_questions()[0], KEYWORD_QUESTION, 10)


def test_full_pipeline_plumbing_with_the_mock_model():
    """The mock model tests the wiring only: its output is never a result, and the adapter
    says so itself (`is_result` False, token counts None)."""
    from patentflow.config import Settings

    a = PatentFlowAdapter(settings=Settings(llm_backend="mock", _env_file=None))
    a.prepare(tiny_corpus())
    run = a.run_question(tiny_questions()[0])
    assert run.question_id == "q1"
    assert run.details["llm_backend"] == "mock" and run.details["is_result"] is False
    assert (run.prompt_tokens, run.completion_tokens) == (None, None)
    assert run.latency_s >= 0
    assert len(run.details["prompts_sha256"]) == 64
    # Whatever the mock found, every document and every citation is from the dataset corpus.
    assert set(run.retrieved_doc_ids) <= {"D1", "D2", "D3", "D4"}
    assert all(c.doc_id in run.retrieved_doc_ids for c in run.claims)
    assert all(c.passage_id.startswith(c.doc_id + ":") for c in run.claims)


def test_a_full_question_reports_the_seconds_spent_in_each_stage():
    """The pipeline times its five stages; the adapter hands those times to the harness.

    With the mock model the times are tiny, so only their shape is checked: all five stages
    are there, none is negative, and together they are not more than the whole question took
    (plus a little for rounding each stage to a millisecond).
    """
    from patentflow.config import Settings

    a = PatentFlowAdapter(settings=Settings(llm_backend="mock", _env_file=None))
    a.prepare(tiny_corpus())
    run = a.run_question(tiny_questions()[0])
    assert list(run.stage_latency_s) == ["plan", "retrieve", "extract", "verify", "synthesize"]
    assert all(seconds >= 0 for seconds in run.stage_latency_s.values())
    assert sum(run.stage_latency_s.values()) <= run.latency_s + 0.01


def test_the_adapter_states_the_settings_a_full_run_depends_on():
    from patentflow.config import Settings

    a = PatentFlowAdapter(
        settings=Settings(llm_backend="mock", max_documents=7, llm_max_tokens=6000, _env_file=None)
    )
    settings = a.run_settings()
    assert settings["max_documents"] == 7 and settings["llm_max_tokens"] == 6000
    assert {"passages_per_document", "llm_context_length", "llm_timeout_s"} <= set(settings)
    # Nothing secret and nothing that names a person or a machine goes into a manifest.
    assert not any("key" in name or "url" in name for name in settings)
