"""The plain pipeline: one question in, one checked answer out. Functions only, no framework.

    retrieve  ->  draft (the model writes claims with quotes)  ->  verify every claim
              ->  keep, mark or drop  ->  answer, or abstain and say why

This is the BASELINE. `prooflayer.agent` is the same task as a graph that plans its searches and
may search again. It is measured against these forty lines in `docs/prooflayer/EVAL.md`
section 5 and does not replace them: it calls this module's `split_claims` and `compose_text`.

The rule that shapes everything here: THE MODEL IS NOT TRUSTED. It proposes; the verifier
decides. A quote is looked up in the stored chunk text. If it is not there, the claim cannot be
`supported`, however sure the model sounded. The answer's text is put together by code from the
claims that passed, so there is no sentence in it without a checked quote behind it.

What happens to a claim after checking:

| verdict            | meaning                                              | what the pipeline does |
|--------------------|------------------------------------------------------|------------------------|
| `supported`        | the quote is in the source and carries the statement | kept                   |
| `partial`          | the quote is real but does not carry all of it       | kept and MARKED (or dropped with `keep_partial=False`) |
| `unsupported`      | quote not found, or it does not back the statement   | dropped                |
| `invalid_citation` | it cites a passage that was never shown              | dropped                |

A dropped claim is not thrown away. It goes into `Answer.dropped` with the checks that failed,
which is the record of what was dropped and why.

When it abstains (`Answer.abstained`, with `abstain_reason` and `abstain_detail`):
- `no_evidence`: retrieval found nothing. The model is not asked.
- `out_of_scope`: the model read the passages and said they do not answer the question.
- `insufficient_support`: the model made claims and none survived checking.
- `model_error`: the model failed (server down, timeout, a reply that does not parse).

`supported` does NOT mean true. It means the checker's rules found the quote in the document
and found the statement's numbers, units and terms in it. Read `docs/prooflayer/VERIFY.md`
for how often those rules agree with an expert (they are far from perfect).
"""

from __future__ import annotations

from collections.abc import Sequence

from prooflayer import tracing
from prooflayer.interfaces import Generator, Retriever, Store, Verifier
from prooflayer.models import (
    AbstainReason,
    Answer,
    Claim,
    RetrievalQuery,
    SearchFilter,
    SupportStatus,
)

DEFAULT_TOP_K = 8
PARTIAL_MARK = "(only partly supported by the quote)"


def why_dropped(claim: Claim) -> str:
    """One line saying why a claim was withheld: its verdict and the checks that failed."""
    failed = [
        f"{c.name} ({c.detail})" if c.detail else c.name for c in claim.checks if not c.passed
    ]
    reason = "; ".join(failed) if failed else "no check failed, the verdict alone decided"
    return f"{claim.support.value}: {reason}"


def split_claims(
    checked: Sequence[Claim], *, keep_partial: bool = True
) -> tuple[list[Claim], list[Claim]]:
    """(kept, dropped). Only `supported` is always kept; `partial` is kept when asked for."""
    keep = {SupportStatus.supported}
    if keep_partial:
        keep.add(SupportStatus.partial)
    kept = [c for c in checked if c.support in keep]
    dropped = [c for c in checked if c.support not in keep]
    return kept, dropped


def source_numbers(claims: Sequence[Claim]) -> dict[str, int]:
    """Chunk id -> the number it gets in the answer text, in order of first use, from 1."""
    numbers: dict[str, int] = {}
    for claim in claims:
        for evidence in claim.evidence:
            if evidence.located and evidence.chunk_id not in numbers:
                numbers[evidence.chunk_id] = len(numbers) + 1
    return numbers


def compose_text(kept: Sequence[Claim]) -> str:
    """The answer text: each kept statement, the number of its source, and a mark if partial.

    Written by code and not by the model on purpose. A model asked to "write up" checked claims
    can add a sentence nobody checked. Plain joining cannot.
    """
    numbers = source_numbers(kept)
    sentences = []
    for claim in kept:
        cites = sorted({numbers[e.chunk_id] for e in claim.evidence if e.located})
        sentence = claim.statement + "".join(f" [{n}]" for n in cites)
        if claim.support is SupportStatus.partial:
            sentence += f" {PARTIAL_MARK}"
        sentences.append(sentence)
    return " ".join(sentences)


def verify_claims(verifier: Verifier, claims: Sequence[Claim], chunks: dict) -> list[Claim]:
    """Check every claim against the passages, inside ONE span.

    One span for the batch and not one per claim: the rule checker takes well under a
    millisecond a claim, and fifty tiny spans would bury the model calls in a trace. The span
    says how many claims went in and how many came out with each verdict.
    """
    with tracing.span(tracing.SPAN_VERIFY, **{tracing.ATTR_CLAIMS: len(claims)}) as current:
        checked = [verifier.verify(claim, chunks) for claim in claims]
        for verdict in sorted({c.support.value for c in checked}):
            count = len([c for c in checked if c.support.value == verdict])
            current.set_attribute(f"prooflayer.verdict.{verdict}", count)
        return checked


def answer_question(
    question: str,
    *,
    retriever: Retriever,
    generator: Generator,
    verifier: Verifier,
    top_k: int = DEFAULT_TOP_K,
    where: SearchFilter | None = None,
    keep_partial: bool = True,
    store: Store | None = None,
) -> Answer:
    """Answer one question from the documents, or say that it cannot be answered and why.

    `retriever`, `generator` and `verifier` are whatever fits the engine's interfaces, which
    is what lets a test hand in a scripted model and the service hand in a real one.
    With `store`, the finished answer is saved before it is returned.
    """
    if not question or not question.strip():
        raise ValueError("the question is empty")
    question = question.strip()

    # 1. Retrieve.
    hits = retriever.retrieve(
        RetrievalQuery(text=question, top_k=top_k, where=where or SearchFilter())
    )

    # 2. Draft. With no passages the generator abstains without asking the model. A model
    #    failure also comes back as an abstention, with the error in `abstain_detail`.
    draft = generator.generate(question, hits)
    if draft.abstained:
        return _finish(draft, store)

    # 3. Verify. The verifier may only look at the passages that were retrieved: a quote
    #    "from" any other chunk is an invalid citation.
    chunks = {hit.chunk.chunk_id: hit.chunk for hit in hits}
    checked = verify_claims(verifier, draft.claims, chunks)

    # 4. Keep, mark or drop.
    kept, dropped = split_claims(checked, keep_partial=keep_partial)
    shared = {
        "answer_id": draft.answer_id,
        "question": question,
        "dropped": dropped,
        "retrieved": list(hits),
        "warnings": list(draft.warnings),
        "usage": draft.usage,
    }

    # 5. Nothing left: abstain. An answer made of claims that failed checking is worse than
    #    no answer, because it looks like one.
    if not kept:
        count = len(dropped)
        verdicts = ", ".join(sorted({c.support.value for c in dropped}))
        return _finish(
            Answer.abstain(
                reason=AbstainReason.insufficient_support,
                detail=f"the model made {count} claim{'s' if count != 1 else ''} and none "
                f"survived checking ({verdicts}); see `dropped` for each one",
                **shared,
            ),
            store,
        )
    return _finish(Answer.from_claims(text=compose_text(kept), claims=kept, **shared), store)


def _finish(answer: Answer, store: Store | None) -> Answer:
    if store is not None:
        store.save_answer(answer)
    return answer


def render_answer(answer: Answer, *, passages: bool = True) -> str:
    """The answer as plain text for a terminal or a report: claims, quotes, places, drops."""
    lines = [f"QUESTION  {answer.question}"]
    if answer.abstained:
        assert answer.abstain_reason is not None
        lines.append(f"ABSTAINED ({answer.abstain_reason.value}): {answer.abstain_detail}")
    else:
        lines.append(f"ANSWER (support: {answer.support.value})  {answer.text}")
    numbers = source_numbers(answer.claims)
    for claim in answer.claims:
        lines.append(f"  {claim.support.value.upper()}  {claim.statement}")
        for evidence in claim.evidence:
            if not evidence.located:
                continue
            first, last = evidence.spans[0], evidence.spans[-1]
            lines.append(f'      quote [{numbers[evidence.chunk_id]}]: "{evidence.quote}"')
            lines.append(
                f"      at: document {evidence.document_id}, page {first.page_number}, "
                f"characters {first.char_start} to {last.char_end}"
                + (f" (in {len(evidence.spans)} pieces)" if len(evidence.spans) > 1 else "")
            )
        for warning in claim.warnings:
            lines.append(f"      note: {warning}")
    for claim in answer.dropped:
        lines.append(f"  DROPPED  {claim.statement}")
        for evidence in claim.evidence:
            lines.append(f'      quote offered: "{evidence.quote}"')
        lines.append(f"      why: {why_dropped(claim)}")
    for warning in answer.warnings:
        lines.append(f"  warning: {warning}")
    if passages and answer.retrieved:
        lines.append(
            f"  PASSAGES READ ({len(answer.retrieved)}, by {answer.retrieved[0].retriever})"
        )
        for number, hit in enumerate(answer.retrieved, start=1):
            used = (
                f" = source [{numbers[hit.chunk.chunk_id]}]"
                if hit.chunk.chunk_id in numbers
                else ""
            )
            start = " ".join(hit.chunk.text.split())[:90]
            lines.append(
                f"      {number}. {hit.chunk.document_id} {hit.chunk.chunk_id}{used}: {start}"
            )
    if answer.usage is not None:
        u = answer.usage
        lines.append(
            f"  MODEL  {u.model}: {u.model_calls} call(s), {u.prompt_tokens} prompt + "
            f"{u.completion_tokens} completion tokens, {u.latency_s:.1f} s"
        )
    return "\n".join(lines)
