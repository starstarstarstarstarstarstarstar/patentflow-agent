"""The HTML report, and the two result fields it needed (error reasons, consistency retest).

Expected numbers are worked out by hand from the tables at the top of
`tests/evalbench_dummy.py`. The made-up expert labels live in a temp copy only.

HAND-WORKED, tiny dataset with the five made-up expert labels (no retest):

    item  expert            dummy verdict     agree?
    s1    supported         supported         yes
    s2    partial           supported         no
    s3    supported         supported         yes
    s4    invalid_citation  unsupported       no
    s5    invalid_citation  invalid_citation  yes
    accuracy = 3 / 5 = 60.0%
    "supported" gate: the dummy says supported for s1, s2, s3 = 3; the expert agrees on 2
      precision = 2 / 3 = 66.7%      recall = 2 / 2 = 100.0%
    the dummy never says "partial": precision for that label is undefined (0 / 0), not 0
    expert reasons: over_generalised 1 (s2), quote_not_in_passage 2 (s4, s5)

HAND-WORKED, the same plus four blind retests:

    item  first pass        retest
    s1    supported         supported
    s2    partial           unsupported        <- disagrees: s2 is disputed, left out of scores
    s3    supported         supported
    s4    invalid_citation  invalid_citation
    raw agreement = 3 / 4 = 0.75
    chance agreement = (2*2 supported + 1*1 invalid_citation) / 4^2 = 5 / 16 = 0.3125
    kappa = (0.75 - 0.3125) / (1 - 0.3125) = 0.4375 / 0.6875 = 7 / 11 = 0.636...
    scores now use s1, s3, s4, s5: accuracy = 3 / 4 = 75.0%
    reasons over usable labels: quote_not_in_passage 2 (s4, s5); s2's reason is not counted

HAND-WORKED, retrieval with pools of k = 2 and grades q1: D1=2, D2=0, D3=2; q2: D3=1:

    word_overlap  q1 top 2 = D1 D2   relevant found 1 of 2 known = 50.0%, both judged
                  q2 top 2 = D3 D4   no grade-2 document known: recall undefined;
                                     D4 unjudged: 1 of 2 judged = 50.0%, NOT COMPARABLE
"""

import re
from pathlib import Path

import pytest
from evalbench_dummy import (
    DummyAdapter,
    add_expert_labels,
    add_relevance_labels,
    build_tiny_dataset,
    copy_without_expert_labels,
    support_label,
    tiny_label_facts,
)
from test_evalbench_recorded import PRICES, Scripted, bump_version

from evalbench import cli
from evalbench.adapters import load_adapter
from evalbench.io import append_jsonl
from evalbench.pools import build_pools, freeze_questions
from evalbench.recorded import run_recorded
from evalbench.report import MOCK_HIDDEN, UNDEFINED, render
from evalbench.runner import AWAITING, run, write_result

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "datasets" / "patent-chem-v1"

SECTIONS = ["about", "expert", "retrieval", "provisional", "recorded", "limitations"]
RETESTS = [
    ("t1", "s1", "supported", None),
    ("t2", "s2", "unsupported", "wrong_entity"),
    ("t3", "s3", "supported", None),
    ("t4", "s4", "invalid_citation", "quote_not_in_passage"),
]


def scored(folder: Path) -> dict:
    """A run of the tiny dataset WITH its label facts file.

    Since 2026-11-26 the page prints an expert figure only when the result carries the
    constructed controls and the labeller attention check (tests/test_evalbench_beside_score.py).
    The tests below that read expert figures off the page therefore run with the facts file.
    """
    return run(folder, DummyAdapter(), k=2, label_facts=tiny_label_facts(folder))


def section(html: str, name: str) -> str:
    """The HTML of one section of the page, cut out by its id."""
    found = re.search(rf'<section id="{name}".*?</section>', html, flags=re.S)
    assert found, f"section '{name}' is missing"
    return found.group(0)


@pytest.fixture
def tiny(tmp_path):
    folder = build_tiny_dataset(tmp_path / "ds")
    assert freeze_questions(folder, confirm=True)[0] == 0
    build_pools(folder, DummyAdapter(), k=2)
    add_expert_labels(folder)
    add_relevance_labels(folder)
    return folder


@pytest.fixture
def tiny_retested(tiny):
    for rid, item, label, reason in RETESTS:
        append_jsonl(
            tiny / "labels" / "support.jsonl",
            support_label(rid, item, label, reason, label_pass="retest"),
        )
    return tiny


@pytest.fixture(scope="module")
def real_html(tmp_path_factory):
    """The page for the real dataset as it stood before any expert label."""
    folder = copy_without_expert_labels(REAL, tmp_path_factory.mktemp("real") / "ds")
    return render(run(folder, load_adapter("patentflow")))


# ------------------------------------------------------------------ new result fields


def test_error_reasons_by_hand(tiny):
    reasons = run(tiny, DummyAdapter(), k=2)["citation_verification"]["expert"]["error_reasons"]
    assert reasons["n_not_supported"] == 3
    assert reasons["counts"]["over_generalised"] == 1
    assert reasons["counts"]["quote_not_in_passage"] == 2
    assert sum(reasons["counts"].values()) == 3
    assert reasons["by_label"]["invalid_citation"]["quote_not_in_passage"] == 2


def test_consistency_retest_by_hand(tiny_retested):
    expert = run(tiny_retested, DummyAdapter(), k=2)["citation_verification"]["expert"]
    retest = expert["consistency_retest"]
    assert (retest["status"], retest["pairs"]) == ("scored", 4)
    assert retest["raw_agreement"] == pytest.approx(0.75)
    assert retest["expected_agreement"] == pytest.approx(5 / 16)
    assert retest["kappa"] == pytest.approx(7 / 11)
    assert retest["too_small_to_interpret"] is True and retest["minimum_pairs_to_interpret"] == 30
    assert retest["disagreements"] == [{"first": "partial", "retest": "unsupported", "count": 1}]
    # The disputed item drops out of the scores and of the reason counts.
    assert (expert["n"], expert["disputed_items_left_out"]) == (4, 1)
    assert expert["accuracy"] == pytest.approx(0.75)
    assert expert["error_reasons"]["counts"]["quote_not_in_passage"] == 2
    assert expert["error_reasons"]["n_not_supported"] == 2


def test_with_no_retest_kappa_is_none_with_a_reason(tiny):
    retest = run(tiny, DummyAdapter(), k=2)["citation_verification"]["expert"]["consistency_retest"]
    assert (retest["pairs"], retest["kappa"], retest["raw_agreement"]) == (0, None, None)
    assert retest["status"] == "no retest pair yet" and retest["too_small_to_interpret"] is True


# ------------------------------------------------------------------ the real dataset: empty state


def test_real_report_has_every_section_in_the_agreed_order(real_html):
    positions = [real_html.index(f'<section id="{name}"') for name in SECTIONS]
    assert positions == sorted(positions)
    assert "EXPERT-VERIFIED results" in section(real_html, "expert")
    assert "PROVISIONAL" in section(real_html, "provisional")
    assert "RECORDED runs" in section(real_html, "recorded")
    about = section(real_html, "about")
    assert "Pooled recall is not exhaustive recall" in about
    assert "information judgments" in about


def test_real_report_expert_section_awaits_labels_and_shows_no_percentage(real_html):
    expert = section(real_html, "expert")
    assert AWAITING in expert
    assert expert.count(AWAITING) >= 15, "every cell of every table reads the same words"
    # No percent sign at all, and no figure dressed as a score.
    assert "%" not in expert
    assert not re.search(r">\s*0(\.0+)?\s*<", expert), "a bare 0 would read as a measurement"
    # Retrieval, state since 2026-11-26: 12 frozen questions with pools, no relevance judgment.
    # Recall is unknown and every recall cell must say so (12 questions for each retriever
    # that can run here; two of the three need no model files).
    retrieval = section(real_html, "retrieval")
    assert retrieval.count(AWAITING) >= 24
    assert "NOT COMPARABLE" in retrieval
    # The only percentage allowed is the judged share, and with nothing judged it is 0.0%.
    # That is a count of work done ("0 of 10"), not a score, and it stands beside its count.
    assert set(re.findall(r"\d+(?:\.\d+)?%", retrieval)) == {"0.0%"}
    assert "0.0% (0 of 10)" in re.sub(r"<[^>]+>", "", retrieval)


def test_real_report_keeps_ai_scores_inside_the_provisional_box(real_html):
    provisional = section(real_html, "provisional")
    assert 'class="provisional"' in provisional
    assert "Not validated performance" in provisional
    assert "92.5%" in provisional  # 37 of the 40 AI-labelled items agree: a change detector
    # The same figure appears nowhere else on the page.
    assert real_html.count("92.5%") == provisional.count("92.5%")
    assert "no recorded run is included" in section(real_html, "recorded")


def test_the_page_loads_nothing_from_the_network(real_html, tiny):
    full = render(run(tiny, DummyAdapter(), k=2))
    for html in (real_html, full):
        for needle in ("http://", "https://", "<script", "<link", "<img", "@import", "url("):
            assert needle not in html, f"'{needle}' means the page is not self-contained"
        assert html.startswith("<!doctype html>") and "<style>" in html


# ------------------------------------------------------------------ with made-up expert labels


def test_expert_section_shows_the_hand_worked_scores(tiny):
    expert = section(render(scored(tiny)), "expert")
    assert AWAITING not in expert
    for figure in ("60.0%", "66.7%", "100.0%", "95% interval"):
        assert figure in expert
    assert "Only 5 labelled items" in expert  # the small-sample warning
    # A precision of 0 / 0 is written in words.
    assert UNDEFINED in expert
    assert "over generalised" in expert and "quote not in passage" in expert
    assert "constructed" in expert and "system output" in expert
    assert "no retest pair yet" in expert


def test_retest_block_shows_kappa_and_the_too_small_flag(tiny_retested):
    expert = section(render(scored(tiny_retested)), "expert")
    assert "0.64" in expert and "75.0%" in expert  # kappa 7/11, raw agreement 3/4
    assert "Too small to interpret" in expert and "4 pairs" in expert
    assert "1 item(s) are left out" in expert


def test_retrieval_section_by_hand(tiny):
    retrieval = section(render(run(tiny, DummyAdapter(), k=2)), "retrieval")
    assert "pooled Recall@2" in retrieval
    assert "50.0%" in retrieval and "1 / 2" in retrieval
    assert "NOT COMPARABLE" in retrieval and "1 unjudged in top 2" in retrieval
    assert "undefined: no relevant document known" in retrieval
    assert "crystal_ball" in retrieval  # the retriever that is not built is named


def test_null_is_words_everywhere(tiny, tmp_path):
    """Strip the tiny dataset of labels: no cell may fall back to a zero or a blank."""
    bare = build_tiny_dataset(tmp_path / "bare")
    html = render(run(bare, DummyAdapter()))
    assert "None" not in html and "null" not in html and "nan" not in html.lower()
    assert "<td></td>" not in html and '<td class="num"></td>' not in html


# ------------------------------------------------------------------ recorded runs on the page


def test_recorded_section_shows_repeats_manifest_and_separate_costs(tiny):
    recorded = run_recorded(tiny, Scripted(), repeats=3, quantisation="Q4_K_M", prices=PRICES)
    html = render(run(tiny, DummyAdapter(), k=2), [("tiny.recorded.json", recorded)])
    part = section(html, "recorded")
    assert "STALE" not in part and "Current: made on the same dataset" in part
    # Mean and range of the scripted run (see tests/test_evalbench_recorded.py).
    assert "66.7%" in part and "50.0% to 100.0%" in part
    assert "3.0 to 5.0" in part and "1,000 to 1,400" in part
    assert "$0.0112" in part
    assert "Manifest of repeat 3 of 3" in part and "Q4_K_M" in part
    assert "model.quantisation" in part and "hardware.cpu" in part
    assert "API charges" in part and "Computing cost" in part


def test_recorded_section_warns_when_the_run_is_stale(tiny):
    recorded = run_recorded(tiny, Scripted(), repeats=3, quantisation="Q4_K_M", prices=PRICES)
    bump_version(tiny, "0.2.0")
    part = section(render(run(tiny, DummyAdapter(), k=2), [("old.json", recorded)]), "recorded")
    assert "STALE: dataset version was 0.1.0, it is now 0.2.0" in part


def test_a_mock_run_shows_no_score_and_a_local_run_two_cost_lines(tiny):
    facts = {"model": "stand-in", "temperature": 0.0, "is_result": False, "runs_locally": True}
    recorded = run_recorded(tiny, Scripted(facts), repeats=3)
    part = section(render(run(tiny, DummyAdapter(), k=2), [("mock.json", recorded)]), "recorded")
    assert "MOCK MODEL" in part and MOCK_HIDDEN in part
    assert "66.7%" not in part and "100.0%" not in part  # the scripted recall is hidden
    assert "$0.0000" in part and "local model: no API is called" in part
    assert "not measured" in part and "is not a computing cost of $0" in part


def test_cli_report_writes_one_file_and_sorts_results_by_tier(tiny, tmp_path, capsys):
    result = write_result(scored(tiny), tmp_path / "r.json")
    recorded = write_result(
        run_recorded(tiny, Scripted(), repeats=3, quantisation="Q4_K_M", prices=PRICES),
        tmp_path / "r.recorded.json",
    )
    assert cli.main(["report", str(result), "--recorded", str(recorded)]) == 0
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "60.0%" in section(html, "expert") and "r.recorded.json" in section(html, "recorded")

    # A recorded file alone still gets a page; the validated sections say nothing was given.
    out = tmp_path / "alone.html"
    assert cli.main(["report", str(recorded), "--out", str(out)]) == 0
    alone = out.read_text(encoding="utf-8")
    assert "no reproducible result file was given" in section(alone, "expert")
    assert "Staleness not checked" in section(alone, "recorded")

    # Passing a reproducible result as a recorded one is refused, and a non-result is an error.
    assert cli.main(["report", str(result), "--recorded", str(result)]) == 1
    junk = tmp_path / "junk.json"
    junk.write_text("{}")
    assert cli.main(["report", str(junk)]) == 2
    capsys.readouterr()
