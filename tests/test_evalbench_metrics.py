"""Hand-worked examples for every metric. Each expected number is derived in a comment, so
the test can be checked with a calculator and does not just repeat the code's own arithmetic."""

import pytest

from evalbench.metrics import (
    accuracy,
    cohen_kappa,
    confusion_matrix,
    gate_scores,
    per_label_scores,
    pooled_recall_at_k,
    summarise_recall,
    wilson_interval,
)

# One question. The expert judged five documents: a, x, y disclose what was asked (grade 2),
# c is on topic only (grade 1), b is not relevant (grade 0). d and e were never judged.
GRADES = {"a": 2, "b": 0, "c": 1, "x": 2, "y": 2}
RANKED = ["a", "b", "c", "d", "e"]


def test_pooled_recall_counts_only_grade_two_as_hits():
    r = pooled_recall_at_k(RANKED, GRADES, k=3)
    # top 3 = a, b, c. Only a is grade 2 -> 1 hit. Known relevant in the pool = a, x, y = 3.
    assert (r.retrieved, r.hits, r.known_relevant) == (3, 1, 3)
    assert r.recall == pytest.approx(1 / 3)
    # all three were judged
    assert (r.judged, r.judged_share, r.fully_judged) == (3, 1.0, True)
    assert r.unjudged_doc_ids == ()


def test_unjudged_documents_are_unknown_not_misses():
    r = pooled_recall_at_k(RANKED, GRADES, k=5)
    # d and e are in the top 5 but nobody judged them: 3 of 5 judged.
    assert (r.judged, r.judged_share) == (3, 0.6)
    assert r.unjudged_doc_ids == ("d", "e")
    assert r.fully_judged is False  # so this score may not be compared yet
    assert r.recall == pytest.approx(1 / 3)


def test_a_retriever_is_not_penalised_for_finding_unjudged_documents():
    # System A returns a judged-irrelevant document; system B returns a never-judged one.
    known = pooled_recall_at_k(["a", "b"], GRADES, k=2)
    novel = pooled_recall_at_k(["a", "d"], GRADES, k=2)
    assert known.recall == novel.recall  # B is not scored below A ...
    assert known.fully_judged and not novel.fully_judged  # ... but B is flagged for review
    # Once the expert judges d as relevant, B's score rises: 2 hits of 4 known relevant.
    judged_later = pooled_recall_at_k(["a", "d"], {**GRADES, "d": 2}, k=2)
    assert judged_later.recall == pytest.approx(2 / 4)
    assert judged_later.fully_judged


def test_recall_is_undefined_when_no_relevant_document_is_known():
    r = pooled_recall_at_k(["b", "c"], {"b": 0, "c": 1}, k=2)
    assert r.known_relevant == 0
    assert r.recall is None  # not 0.0: there was nothing to find


def test_an_empty_result_list_is_a_real_miss():
    r = pooled_recall_at_k([], GRADES, k=10)
    assert r.recall == 0.0  # three relevant documents are known and none was returned
    assert r.judged_share is None  # nothing retrieved, so no share to report
    assert r.fully_judged is True


def test_fewer_results_than_k():
    r = pooled_recall_at_k(["a", "x"], GRADES, k=10)
    assert (r.retrieved, r.hits) == (2, 2)
    assert r.recall == pytest.approx(2 / 3)


def test_bad_rankings_are_rejected():
    with pytest.raises(ValueError, match="repeats a document"):
        pooled_recall_at_k(["a", "a"], GRADES, k=2)
    with pytest.raises(ValueError, match="at least 1"):
        pooled_recall_at_k(["a"], GRADES, k=0)


def test_summary_averages_scored_questions_and_reports_open_ones():
    q1 = pooled_recall_at_k(RANKED, GRADES, k=3)  # recall 1/3, fully judged
    q2 = pooled_recall_at_k(["a", "x"], GRADES, k=2)  # recall 2/3, fully judged
    q3 = pooled_recall_at_k(["b"], {"b": 0}, k=1)  # no known relevant -> not scored
    s = summarise_recall([q1, q2, q3])
    assert (s.questions, s.scored) == (3, 2)
    assert s.mean_recall == pytest.approx((1 / 3 + 2 / 3) / 2)  # = 0.5
    assert s.comparable is True

    q4 = pooled_recall_at_k(RANKED, GRADES, k=5)  # holds unjudged d, e
    s2 = summarise_recall([q1, q4])
    assert s2.not_fully_judged == 1
    assert s2.comparable is False
    # judged shares 1.0 and 0.6 -> mean 0.8
    assert s2.mean_judged_share == pytest.approx(0.8)


def test_summary_of_nothing_is_not_comparable():
    s = summarise_recall([])
    assert s.mean_recall is None and s.comparable is False


def test_wilson_interval_nine_of_ten():
    # p = 0.9, n = 10, z = 1.96 (z*z = 3.8416)
    # centre = (0.9 + 3.8416/20) / (1 + 3.8416/10) = 1.09208 / 1.38416 = 0.7890
    # half   = 1.96 * sqrt(0.9*0.1/10 + 3.8416/400) / 1.38416
    #        = 1.96 * sqrt(0.018604) / 1.38416 = 0.1931
    low, high = wilson_interval(9, 10)
    assert low == pytest.approx(0.5958, abs=5e-4)
    assert high == pytest.approx(0.9821, abs=5e-4)


def test_wilson_interval_edges():
    assert wilson_interval(0, 0) is None  # nothing measured
    low, high = wilson_interval(0, 10)
    assert low == 0.0
    # upper = z*z / (n + z*z) = 3.8416 / 13.8416 = 0.2775
    assert high == pytest.approx(0.2775, abs=5e-4)
    with pytest.raises(ValueError):
        wilson_interval(11, 10)


LABELS = ["supported", "partial", "unsupported"]
GOLD = ["supported"] * 4 + ["partial"] * 2 + ["unsupported"] * 2
PRED = [
    "supported",
    "supported",
    "supported",
    "partial",  # 3 of 4 supported found; 1 called partial
    "supported",
    "partial",  # one partial let through as supported
    "unsupported",
    "unsupported",
]


def test_confusion_matrix_is_gold_then_predicted():
    m = confusion_matrix(GOLD, PRED, LABELS)
    assert m["supported"] == {"supported": 3, "partial": 1, "unsupported": 0}
    assert m["partial"] == {"supported": 1, "partial": 1, "unsupported": 0}
    assert m["unsupported"] == {"supported": 0, "partial": 0, "unsupported": 2}
    assert accuracy(m) == pytest.approx(6 / 8)


def test_per_label_scores():
    s = per_label_scores(confusion_matrix(GOLD, PRED, LABELS))
    # supported: predicted 4 times, 3 correct -> precision 0.75; 4 truly supported -> recall 0.75
    assert (s["supported"].predicted, s["supported"].correct, s["supported"].support) == (4, 3, 4)
    assert s["supported"].precision == pytest.approx(0.75)
    assert s["supported"].recall == pytest.approx(0.75)
    assert s["supported"].f1 == pytest.approx(0.75)
    # partial: predicted twice, 1 correct -> 0.5; 2 truly partial -> 0.5
    assert s["partial"].precision == pytest.approx(0.5)
    assert s["unsupported"].precision == 1.0
    assert s["supported"].precision_interval == wilson_interval(3, 4)


def test_a_label_never_predicted_has_no_precision():
    m = confusion_matrix(["supported", "partial"], ["supported", "supported"], LABELS)
    s = per_label_scores(m)
    assert s["partial"].precision is None  # never predicted: nothing to measure
    assert s["partial"].recall == 0.0  # one true partial, not found: a real miss
    assert s["unsupported"].recall is None  # no true unsupported item in the sample


def test_gate_scores_fold_everything_else_together():
    g = gate_scores(GOLD, PRED, positive="supported")
    # let through: 4 claims, 3 of them truly supported
    assert g.precision == pytest.approx(0.75)
    assert g.recall == pytest.approx(0.75)


def test_mismatched_lengths_and_unknown_labels_are_rejected():
    with pytest.raises(ValueError, match="gold labels but"):
        confusion_matrix(["supported"], [], LABELS)
    with pytest.raises(ValueError, match="outside the allowed set"):
        confusion_matrix(["supported"], ["maybe"], LABELS)


def test_cohen_kappa_textbook_example():
    # 50 items, two passes, labels yes/no:
    #   both yes 20, first yes / second no 5, first no / second yes 10, both no 15
    # observed agreement = (20 + 15) / 50 = 0.70
    # first says yes 25/50, second says yes 30/50 -> chance both yes = 0.5 * 0.6 = 0.30
    #                                              chance both no  = 0.5 * 0.4 = 0.20
    # expected = 0.50; kappa = (0.70 - 0.50) / (1 - 0.50) = 0.40
    first = ["yes"] * 25 + ["no"] * 25
    second = ["yes"] * 20 + ["no"] * 5 + ["yes"] * 10 + ["no"] * 15
    a = cohen_kappa(first, second)
    assert a.n == 50
    assert a.raw_agreement == pytest.approx(0.70)
    assert a.expected_agreement == pytest.approx(0.50)
    assert a.kappa == pytest.approx(0.40)
    assert a.disagreements == {("yes", "no"): 5, ("no", "yes"): 10}


def test_cohen_kappa_edges():
    assert cohen_kappa([2, 0, 1], [2, 0, 1]).kappa == pytest.approx(1.0)
    # Both passes gave every item the same single label: chance agreement is total, so kappa
    # has no meaning. Raw agreement is still reported.
    same = cohen_kappa(["supported"] * 5, ["supported"] * 5)
    assert same.kappa is None and same.raw_agreement == 1.0
    assert cohen_kappa([], []).kappa is None
    with pytest.raises(ValueError):
        cohen_kappa(["a"], [])
