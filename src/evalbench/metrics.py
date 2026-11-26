"""The metric definitions. Pure functions: same input, same output, no files, no model.

Every number a report shows is computed here, and every function has a hand-worked example in
`tests/test_evalbench_metrics.py`.

A rule that runs through the whole module: a score that cannot be computed is `None`, never 0.
A precision of 0 means "everything it accepted was wrong"; `None` means "it accepted nothing,
so there is nothing to measure". Printing the second as 0 would be a false statement.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

Z_95 = 1.959964  # two-sided 95% point of the normal distribution


# --------------------------------------------------------------------------------------
# Uncertainty
# --------------------------------------------------------------------------------------


def wilson_interval(successes: int, n: int, z: float = Z_95) -> tuple[float, float] | None:
    """95% interval for a proportion measured as `successes` out of `n`.

    The Wilson interval is used because it stays sensible for small samples and for
    proportions near 0 or 1, where the textbook "p plus or minus" interval breaks down.
    """
    if n < 0 or not 0 <= successes <= max(n, 0):
        raise ValueError(f"need 0 <= successes <= n, got {successes} of {n}")
    if n == 0:
        return None
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def mcnemar_exact(only_first_right: int, only_second_right: int) -> float:
    """Two systems judged the SAME items: is one right more often than the other?

    Items where both are right, or both wrong, say nothing about a difference. Only the
    items where exactly one of the two is right count. If the two systems were equally good,
    each such item would be a coin toss: as likely to favour the first as the second. The
    value returned is the chance that a fair coin gives a split at least as uneven as the
    one seen (the exact McNemar test, two-sided). Small = hard to explain by chance.

    By hand: 1 against 4 is 5 tosses. A split as uneven as that is 0, 1, 4 or 5 heads:
    (1 + 5 + 5 + 1) / 32 = 0.375. No item differing at all gives 1.0.
    """
    n = only_first_right + only_second_right
    if n == 0:
        return 1.0
    fewer = min(only_first_right, only_second_right)
    # math.comb(n, k) = the number of ways to get k heads in n tosses.
    one_tail = sum(math.comb(n, k) for k in range(fewer + 1)) / 2**n
    return min(1.0, 2 * one_tail)


def _ratio(num: int, den: int) -> float | None:
    return num / den if den else None


# --------------------------------------------------------------------------------------
# Retrieval
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PooledRecall:
    """Pooled Recall@K for one question.

    This is recall against the documents an expert has judged, not against the whole corpus.
    A relevant document that nobody nominated for judging is invisible to it.
    """

    k: int
    retrieved: int  # documents in the top k (fewer than k if the system returned fewer)
    hits: int  # top-k documents judged relevant
    known_relevant: int  # documents judged relevant anywhere in the pool
    judged: int  # top-k documents that have any judgment
    unjudged_doc_ids: tuple[str, ...]  # top-k documents nobody has judged: unknown, not wrong
    recall: float | None  # hits / known_relevant; None when no relevant document is known
    judged_share: float | None  # judged / retrieved; None when nothing was retrieved
    fully_judged: bool  # only then may this score be compared with another system's


def pooled_recall_at_k(
    ranked_doc_ids: Sequence[str],
    grades: Mapping[str, int],
    k: int,
    relevant_grade: int = 2,
) -> PooledRecall:
    """Score one ranked list against the judged pool.

    `grades` holds the expert's grade for every judged document of this question. A document
    missing from `grades` is unjudged: it is counted as neither a hit nor a miss, and it is
    listed so it can be sent for judging.
    """
    if k < 1:
        raise ValueError("k must be at least 1")
    if len(ranked_doc_ids) != len(set(ranked_doc_ids)):
        raise ValueError("the ranked list repeats a document; a ranking must not")

    top = list(ranked_doc_ids[:k])
    judged = [d for d in top if d in grades]
    unjudged = tuple(d for d in top if d not in grades)
    hits = sum(1 for d in judged if grades[d] >= relevant_grade)
    known_relevant = sum(1 for g in grades.values() if g >= relevant_grade)
    return PooledRecall(
        k=k,
        retrieved=len(top),
        hits=hits,
        known_relevant=known_relevant,
        judged=len(judged),
        unjudged_doc_ids=unjudged,
        recall=_ratio(hits, known_relevant),
        judged_share=_ratio(len(judged), len(top)),
        fully_judged=not unjudged,
    )


@dataclass(frozen=True)
class RecallSummary:
    questions: int
    scored: int  # questions with at least one known relevant document
    mean_recall: float | None  # average over the scored questions
    mean_judged_share: float | None
    not_fully_judged: int  # questions whose top k holds an unjudged document
    comparable: bool  # True only when every question is fully judged


def summarise_recall(per_question: Sequence[PooledRecall]) -> RecallSummary:
    recalls = [r.recall for r in per_question if r.recall is not None]
    shares = [r.judged_share for r in per_question if r.judged_share is not None]
    open_questions = sum(1 for r in per_question if not r.fully_judged)
    return RecallSummary(
        questions=len(per_question),
        scored=len(recalls),
        mean_recall=sum(recalls) / len(recalls) if recalls else None,
        mean_judged_share=sum(shares) / len(shares) if shares else None,
        not_fully_judged=open_questions,
        comparable=bool(per_question) and open_questions == 0,
    )


# --------------------------------------------------------------------------------------
# Classification: a system's verdicts against the expert's labels
# --------------------------------------------------------------------------------------


def confusion_matrix(
    gold: Sequence[str], predicted: Sequence[str], labels: Sequence[str]
) -> dict[str, dict[str, int]]:
    """Counts as matrix[gold label][predicted label]."""
    if len(gold) != len(predicted):
        raise ValueError(f"{len(gold)} gold labels but {len(predicted)} predictions")
    matrix = {g: dict.fromkeys(labels, 0) for g in labels}
    for g, p in zip(gold, predicted):
        if g not in matrix or p not in matrix:
            raise ValueError(f"label outside the allowed set: gold={g!r} predicted={p!r}")
        matrix[g][p] += 1
    return matrix


@dataclass(frozen=True)
class LabelScore:
    label: str
    support: int  # how many items truly have this label
    predicted: int  # how many items the system gave this label
    correct: int
    precision: float | None  # correct / predicted
    recall: float | None  # correct / support
    f1: float | None
    precision_interval: tuple[float, float] | None
    recall_interval: tuple[float, float] | None


def _f1(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None:
        return None
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def per_label_scores(matrix: Mapping[str, Mapping[str, int]]) -> dict[str, LabelScore]:
    out: dict[str, LabelScore] = {}
    for label in matrix:
        correct = matrix[label][label]
        support = sum(matrix[label].values())
        predicted = sum(row[label] for row in matrix.values())
        precision, recall = _ratio(correct, predicted), _ratio(correct, support)
        out[label] = LabelScore(
            label=label,
            support=support,
            predicted=predicted,
            correct=correct,
            precision=precision,
            recall=recall,
            f1=_f1(precision, recall),
            precision_interval=wilson_interval(correct, predicted),
            recall_interval=wilson_interval(correct, support),
        )
    return out


def accuracy(matrix: Mapping[str, Mapping[str, int]]) -> float | None:
    total = sum(sum(row.values()) for row in matrix.values())
    return _ratio(sum(matrix[label][label] for label in matrix), total)


def gate_scores(gold: Sequence[str], predicted: Sequence[str], positive: str) -> LabelScore:
    """Treat one label as "let through" and everything else as "held back".

    With positive="supported" the precision is citation precision: of the claims the system
    would put in a report, the share an expert agrees are supported.
    """
    fold = [positive, "other"]
    matrix = confusion_matrix(
        [g if g == positive else "other" for g in gold],
        [p if p == positive else "other" for p in predicted],
        fold,
    )
    return per_label_scores(matrix)[positive]


# --------------------------------------------------------------------------------------
# Agreement between two sets of labels on the same items
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Agreement:
    n: int
    raw_agreement: float | None  # share of items given the same label twice
    expected_agreement: float | None  # share that would match by chance alone
    kappa: float | None  # None when undefined (no items, or chance agreement is total)
    disagreements: dict[tuple[str, str], int]  # (first label, second label) -> count


def cohen_kappa(first: Sequence[str | int], second: Sequence[str | int]) -> Agreement:
    """Cohen's kappa: agreement beyond what chance would give.

    1.0 is perfect agreement, 0.0 is no better than chance. Raw agreement alone flatters when
    one label dominates: two people who each say "supported" 90% of the time agree 82% of the
    time by chance. Kappa subtracts that.
    """
    if len(first) != len(second):
        raise ValueError(f"{len(first)} first labels but {len(second)} second labels")
    n = len(first)
    if n == 0:
        return Agreement(0, None, None, None, {})

    a, b = [str(x) for x in first], [str(x) for x in second]
    observed = sum(1 for x, y in zip(a, b) if x == y) / n
    count_a, count_b = Counter(a), Counter(b)
    expected = sum(count_a[c] * count_b[c] for c in count_a.keys() | count_b.keys()) / (n * n)
    kappa = None if math.isclose(expected, 1.0) else (observed - expected) / (1 - expected)
    disagreements = Counter((x, y) for x, y in zip(a, b) if x != y)
    return Agreement(n, observed, expected, kappa, dict(disagreements))
