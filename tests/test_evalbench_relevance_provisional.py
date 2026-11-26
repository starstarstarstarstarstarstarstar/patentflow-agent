"""AI relevance grades stay in the PROVISIONAL retrieval block and never reach the expert one.

HAND-WORKED, tiny dataset, pools of k = 2 (see `tests/evalbench_dummy.py`):

    expert grades  q1: D1=2 D2=0 D3=2          q2: D3=1 (D4 not judged)
    AI grades      q1: D1=2 D2=2 D3=0          q2: D4=2, every other pooled document 1

    word_overlap  q1 top 2 = D1 D2   expert: 1 of 2 known = 50.0%    AI: 2 of 2 known = 100.0%
                  q2 top 2 = D3 D4   expert: undefined               AI: 1 of 1 known = 100.0%
    reverse_id    q1 top 2 = D3 D2   expert: 1 of 2 = 50.0%          AI: 1 of 2 = 50.0%
"""

from __future__ import annotations

import re

import pytest
from evalbench_dummy import (
    RELEVANCE_JUDGE_FILE,
    DummyAdapter,
    add_expert_labels,
    add_relevance_judge_labels,
    add_relevance_labels,
    build_tiny_dataset,
)

from evalbench.pools import build_pools, freeze_questions
from evalbench.relevance_judge import NO_CALIBRATION
from evalbench.report import render
from evalbench.runner import AWAITING, run, validate


def section(html: str, name: str) -> str:
    found = re.search(rf'<section id="{name}".*?</section>', html, flags=re.S)
    assert found, f"section '{name}' is missing"
    return found.group(0)


@pytest.fixture
def pooled(tmp_path):
    """The tiny dataset with frozen questions and pools. No label of any kind for relevance."""
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    build_pools(folder, DummyAdapter(), k=2)
    return folder


def recalls(block: dict) -> list:
    return [q["recall"] for data in block["retrievers"].values() for q in data["per_question"]]


def test_ai_grades_alone_leave_the_expert_retrieval_block_awaiting(pooled):
    add_relevance_judge_labels(pooled)
    result = run(pooled, DummyAdapter(), k=2)

    expert = result["retrieval"]
    assert expert["status"] == AWAITING
    assert recalls(expert) and all(r is None for r in recalls(expert))
    assert all(
        q["judged_in_pool"] == 0
        for data in expert["retrievers"].values()
        for q in data["per_question"]
    )
    assert result["items"]["relevance_judgments"] == 0  # an AI grade is not a judgment here

    prov = result["retrieval_provisional"]
    assert prov["provisional"] is True
    assert prov["measured_against"] == "provisional AI"
    assert prov["status"] == "scored against provisional AI grades"
    assert prov["judge"]["calibration"] == {
        "status": "not calibrated",
        "possible": False,
        "reason": NO_CALIBRATION,
    }
    q1, q2 = prov["retrievers"]["word_overlap"]["per_question"]
    assert (q1["hits"], q1["known_relevant"], q1["recall"]) == (2, 2, 1.0)
    assert (q2["hits"], q2["known_relevant"], q2["recall"]) == (1, 1, 1.0)
    assert prov["retrievers"]["reverse_id"]["per_question"][0]["recall"] == 0.5
    summary = prov["retrievers"]["word_overlap"]["summary"]
    assert (summary["mean_recall"], summary["mean_judged_share"]) == (1.0, 1.0)
    assert (summary["hits"], summary["known_relevant"]) == (3, 3)
    low, high = summary["mean_recall_interval"]
    assert low <= 1.0 <= high
    assert prov["judge"]["pairs_judged"] == prov["judge"]["pairs_in_pools"]
    assert prov["judge"]["judged_share"] == 1.0
    assert prov["pools"]["current"] == 2


def test_the_expert_block_is_the_same_with_and_without_the_ai_grades(pooled):
    add_expert_labels(pooled)
    add_relevance_labels(pooled)
    before = run(pooled, DummyAdapter(), k=2)
    add_relevance_judge_labels(pooled)
    after = run(pooled, DummyAdapter(), k=2)

    assert after["retrieval"] == before["retrieval"]
    assert after["items"]["relevance_judgments"] == before["items"]["relevance_judgments"] == 4
    # The same question, the same ranking, two different answers: 0.5 by the expert, 1.0 by the AI.
    assert after["retrieval"]["retrievers"]["word_overlap"]["per_question"][0]["recall"] == 0.5
    prov = after["retrieval_provisional"]["retrievers"]["word_overlap"]["per_question"][0]
    assert prov["recall"] == 1.0
    assert before["retrieval_provisional"]["status"] == "no relevance judge grades"
    assert before["retrieval_provisional"]["retrievers"] is None


def test_validate_refuses_ai_and_expert_relevance_records_in_each_others_files(pooled):
    add_relevance_judge_labels(pooled, kind="expert")
    problems = " ".join(validate(pooled).problems)
    assert RELEVANCE_JUDGE_FILE in problems and "not 'ai' labels" in problems


def test_validate_refuses_an_ai_grade_for_a_pair_that_is_in_no_pool(pooled):
    add_relevance_judge_labels(pooled, extra=[("q1", "D4", 2)])
    problems = " ".join(validate(pooled).problems)
    assert RELEVANCE_JUDGE_FILE in problems and "do not exist" in problems


def test_validate_counts_the_ai_grades(pooled):
    add_relevance_judge_labels(pooled)
    checked = validate(pooled)
    assert checked.ok, checked.problems
    assert checked.counts["judge_relevance_records"] > 0
    assert checked.counts["expert_relevance_records"] == 0


def test_the_page_keeps_ai_recall_out_of_the_expert_retrieval_section(pooled):
    add_relevance_judge_labels(pooled)
    html = render(run(pooled, DummyAdapter(), k=2))

    expert = section(html, "retrieval")
    assert "awaiting expert labels" in expert
    assert "100.0%" not in expert and "2 / 2" not in expert

    prov = section(html, "retrieval-provisional")
    assert "PROVISIONAL" in prov and "Not a result" in prov
    assert "100.0%" in prov and "2 / 2" in prov
    assert "cannot be" in prov and "no expert relevance label" in prov
    assert "AI-written, unreviewed questions" in prov
    assert "95% interval" in prov
    # The expert section comes first, the provisional one after it.
    assert html.index('<section id="retrieval"') < html.index('<section id="retrieval-provisional"')


def test_the_page_says_so_when_no_relevance_judge_has_run(pooled):
    prov = section(render(run(pooled, DummyAdapter(), k=2)), "retrieval-provisional")
    assert "PROVISIONAL" in prov and "no relevance judge" in prov.lower()
    assert "%" not in prov.replace("95%", "")


def test_the_heading_row_shows_retriever_names_not_markup(pooled):
    add_relevance_judge_labels(pooled)
    prov = section(render(run(pooled, DummyAdapter(), k=2)), "retrieval-provisional")
    assert "&lt;code&gt;" not in prov
    assert "every document in each one's top 2 has a grade" in prov
    assert "NOT COMPARABLE" not in prov


def test_a_half_graded_pool_is_marked_not_comparable(pooled):
    """Seen on a rehearsal page: with 91 of 225 pairs graded the page still said every top
    document was judged. With an ungraded document in a top K it must say NOT COMPARABLE."""
    add_relevance_judge_labels(pooled, skip=[("q1", "D2")])
    result = run(pooled, DummyAdapter(), k=2)
    block = result["retrieval_provisional"]
    assert block["judge"]["pairs_judged"] == block["judge"]["pairs_in_pools"] - 1
    assert block["retrievers"]["word_overlap"]["summary"]["comparable"] is False
    prov = section(render(result), "retrieval-provisional")
    assert "NOT COMPARABLE" in prov
    assert "has a grade, so the rows can be set side by side" not in prov


def test_on_the_real_dataset_every_pooled_pair_has_an_ai_grade_and_no_expert_cell_is_filled():
    """The real files, as committed: 322 AI grades (225 from the first pools, 70 + 27 for the
    documents appended in build step 11), and an expert retrieval block that still awaits
    labels. If an expert relevance label is ever added, the first half still holds."""
    from pathlib import Path

    from evalbench.adapters import load_adapter

    real = Path(__file__).resolve().parents[1] / "datasets" / "patent-chem-v1"
    result = run(real, load_adapter("patentflow"))
    prov = result["retrieval_provisional"]
    assert prov["provisional"] is True and prov["measured_against"] == "provisional AI"
    assert prov["judge"]["pairs_judged"] == prov["judge"]["pairs_in_pools"] == 322
    assert prov["judge"]["calibration"]["possible"] is False
    assert all(d["summary"]["comparable"] for d in prov["retrievers"].values())
    if not (real / "labels" / "relevance.jsonl").is_file():
        assert result["retrieval"]["status"] == AWAITING
        assert all(r is None for r in recalls(result["retrieval"]))
