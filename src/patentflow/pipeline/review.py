"""Stage 6: human review. Reviewers accept, exclude or edit facts, then approve the report.

Edits are re-verified against the original quote, so a reviewer cannot push an unsupported
statement into an approved report; the report only ever contains facts whose (possibly edited)
statement passes verification.
"""

from __future__ import annotations

from patentflow.llm.base import LLMClient
from patentflow.pipeline.synthesis import synthesize
from patentflow.pipeline.verification import PROSECUTION_LABEL_WORDS, check_fact
from patentflow.schemas import FactReview, ResearchRun, ReviewDecision, RunStatus, utcnow


class ReviewError(ValueError):
    pass


def apply_review(
    run: ResearchRun,
    fact_id: str,
    decision: ReviewDecision,
    edited_statement: str | None = None,
    note: str | None = None,
) -> FactReview:
    if run.status not in (RunStatus.awaiting_review,):
        raise ReviewError(f"run is {run.status.value}; only runs awaiting review can be edited")
    fact = run.fact(fact_id)
    if fact is None:
        raise ReviewError(f"unknown fact {fact_id}")
    docs = {d.publication_number: d for d in run.documents}
    labels = PROSECUTION_LABEL_WORDS if run.kind == "prosecution" else frozenset()
    if decision == ReviewDecision.edited:
        if not edited_statement or len(edited_statement.strip()) < 3:
            raise ReviewError("an edit needs the new statement text")
        edited_statement = edited_statement.strip()
        v = check_fact(fact, docs, statement=edited_statement, extra_label_words=labels)
        v.warnings.append("statement edited by reviewer; re-verified against the original quote")
        run.verifications[fact_id] = v
    elif fact_id in run.verifications and decision != ReviewDecision.excluded:
        prev = run.reviews.get(fact_id)
        if prev and prev.decision == ReviewDecision.edited:  # undoing an edit: re-check original
            run.verifications[fact_id] = check_fact(fact, docs, extra_label_words=labels)
    review = FactReview(
        fact_id=fact_id,
        decision=decision,
        edited_statement=edited_statement if decision == ReviewDecision.edited else None,
        note=note,
        reviewed_at=utcnow(),
    )
    run.reviews[fact_id] = review
    return review


def review_counts(run: ResearchRun) -> dict[str, int]:
    counts = {d.value: 0 for d in ReviewDecision}
    for f in run.facts:
        r = run.reviews.get(f.fact_id)
        counts[(r.decision if r else ReviewDecision.pending).value] += 1
    return counts


def approve(run: ResearchRun, llm: LLMClient, *, require_all_reviewed: bool = False) -> ResearchRun:
    if run.status != RunStatus.awaiting_review:
        raise ReviewError(f"run is {run.status.value}; only runs awaiting review can be approved")
    if require_all_reviewed:
        pending = [
            f.fact_id
            for f in run.facts
            if f.fact_id in run.report_fact_ids()
            and (
                f.fact_id not in run.reviews
                or run.reviews[f.fact_id].decision == ReviewDecision.pending
            )
        ]
        if pending:
            raise ReviewError(f"{len(pending)} reportable facts are still pending review")
    if not run.report_fact_ids():
        raise ReviewError("no verified facts remain; nothing to approve")
    # Rebuild the synthesis from what survived review, using edited statements.
    edited = {
        fid: r.edited_statement
        for fid, r in run.reviews.items()
        if r.decision == ReviewDecision.edited and r.edited_statement
    }
    originals = {}
    for f in run.facts:
        if f.fact_id in edited:
            originals[f.fact_id] = f.statement
            f.statement = edited[f.fact_id]
    try:
        run.synthesis = synthesize(run, llm)
    finally:
        for f in run.facts:
            if f.fact_id in originals:
                f.statement = originals[f.fact_id]
    run.status = RunStatus.approved
    run.approved_at = utcnow()
    return run
