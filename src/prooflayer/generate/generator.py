"""Drafting an answer: the model reads numbered passages and returns statements with quotes.

What the model is asked for is deliberately small: for each claim a sentence, the NUMBER of the
passage it read it in, and words copied from that passage. It is not asked for a chunk id, a
page or a character position, because it would make them up. The code turns the passage number
back into the chunk, and the verifier later finds the quote in the stored text.

What comes out of `QuoteGenerator.generate` is a DRAFT. Every claim is `unverified`. Nothing in
it has been checked against a document. `prooflayer.pipeline.answer_question` does the checking.

Why the output models are separate from `prooflayer.models.Claim` and `Answer`: those carry
length limits and a date, and a schema with `minLength` or `format` switches the local model's
structured output off (see `client.grammar_safe_schema`). The models here have plain fields and
one `maxItems`, which is the keyword that stops a list from running on until the tokens end.
"""

from __future__ import annotations

import time
from collections.abc import Sequence

from pydantic import BaseModel, Field

from prooflayer.generate.client import LLMError, ModelClient
from prooflayer.ids import stable_id
from prooflayer.models import AbstainReason, Answer, Claim, Evidence, RetrievedChunk, Usage

PROMPT_VERSION = "answer/1"
MAX_CLAIMS = 6
# About 3,500 tokens of passages for chemistry text: room to spare in a 16,384-token window
# beside the instructions and the answer.
DEFAULT_CONTEXT_CHARS = 12_000
UNKNOWN_DOCUMENT = "unknown"

SYSTEM_PROMPT = f"""\
You answer a question using ONLY the numbered passages you are given. You do not use anything
you know from elsewhere.

Return claims. Each claim is:
- statement: ONE sentence that says ONE thing and answers part of the question.
- passage: the number of the ONE passage the quote comes from.
- quote: words copied from that passage, character for character, as one unbroken run of text
  (one sentence or part of one, at most about 40 words). Never join text from two places.
  Never write "..." inside a quote. Never correct or shorten the passage's wording.

Rules:
1. The quote alone must carry the whole statement. Every number, unit, chemical name and
   formula in the statement must be inside the quote. If it is not in the quote, leave it out
   of the statement.
2. Do not say more than the quote says. Do not turn "may" or "preferably" into "is".
3. At most {MAX_CLAIMS} claims. Three good claims are better than six weak ones.
4. If the passages do not answer the question, set answerable to false, say why in one
   sentence in reason, and return an empty list of claims. Saying "the passages do not answer
   this" is a correct answer; a guess is not.
5. When answerable is true, reason is an empty string.
"""


class DraftClaim(BaseModel):
    statement: str = Field(description="One sentence that says one thing.")
    passage: int = Field(description="The number of the one passage the quote is copied from.")
    quote: str = Field(description="Words copied character for character from that passage.")


class DraftAnswer(BaseModel):
    answerable: bool = Field(description="False when the passages do not answer the question.")
    reason: str = Field(description="Why not answerable, in one sentence. Empty otherwise.")
    # max_length on a LIST becomes `maxItems` in the schema, which the grammar understands.
    claims: list[DraftClaim] = Field(max_length=MAX_CLAIMS)


def passages_that_fit(
    context: Sequence[RetrievedChunk], max_chars: int
) -> tuple[list[RetrievedChunk], int]:
    """The best passages, in order, until the character budget is used up.

    Returns the passages to show and how many were left out. The first passage is always shown,
    even if it alone is over the budget: an answer from one long passage beats no answer.
    """
    shown: list[RetrievedChunk] = []
    used = 0
    for hit in context:
        size = len(hit.chunk.text)
        if shown and used + size > max_chars:
            break
        shown.append(hit)
        used += size
    return shown, len(context) - len(shown)


def user_prompt(question: str, shown: Sequence[RetrievedChunk]) -> str:
    """The question and the passages, numbered from 1. The number is how the model cites."""
    parts = [f"Question: {question}", "", "Passages:"]
    for number, hit in enumerate(shown, start=1):
        # The heading path says where in the document the passage sits. It is context for the
        # reader; it is NOT part of the chunk's text, so a quote must not be taken from it.
        where = " > ".join(hit.chunk.heading_path)
        label = f"[{number}]" + (f" (section: {where})" if where else "")
        parts += ["", label, hit.chunk.text]
    return "\n".join(parts)


class QuoteGenerator:
    """The engine's `Generator`: one model call, claims with quotes, all of them unverified."""

    def __init__(
        self,
        client: ModelClient,
        *,
        max_tokens: int = 1500,
        max_context_chars: int = DEFAULT_CONTEXT_CHARS,
    ) -> None:
        self.client = client
        self.max_tokens = max_tokens
        self.max_context_chars = max_context_chars
        self.name = f"quote-generator/{PROMPT_VERSION}:{client.model}"

    def _usage(self, before: tuple[int, int, int], started: float) -> Usage:
        # The client keeps running totals; what THIS answer cost is the difference. A stand-in
        # client without counters simply reports zeros.
        calls, prompt, completion = self._totals()
        return Usage(
            model=self.client.model,
            model_calls=max(0, calls - before[0]),
            prompt_tokens=max(0, prompt - before[1]),
            completion_tokens=max(0, completion - before[2]),
            latency_s=max(0.0, time.monotonic() - started),
        )

    def _totals(self) -> tuple[int, int, int]:
        c = self.client
        return (
            int(getattr(c, "calls", 0)),
            int(getattr(c, "prompt_tokens", 0)),
            int(getattr(c, "completion_tokens", 0)),
        )

    def generate(self, question: str, context: Sequence[RetrievedChunk]) -> Answer:
        retrieved = list(context)
        answer_id = stable_id("ans", self.name, question, *[h.chunk.chunk_id for h in retrieved])
        if not retrieved:
            # Nothing to read: do not ask the model at all. Asked with no passages it would
            # answer from memory, which is exactly what this engine must not hand out.
            return Answer.abstain(
                answer_id=answer_id,
                question=question,
                reason=AbstainReason.no_evidence,
                detail="retrieval found no passage, so the model was not asked",
            )

        shown, left_out = passages_that_fit(retrieved, self.max_context_chars)
        warnings = []
        if left_out:
            warnings.append(
                f"{left_out} of {len(retrieved)} retrieved passages were not shown to the model "
                f"(limit {self.max_context_chars} characters)"
            )

        before, started = self._totals(), time.monotonic()
        try:
            draft = self.client.complete(
                SYSTEM_PROMPT, user_prompt(question, shown), DraftAnswer, self.max_tokens
            )
        except LLMError as e:
            # The model failing is not a reason to crash the caller, and it is certainly not a
            # reason to answer anyway. Say that no answer exists, and why.
            return Answer.abstain(
                answer_id=answer_id,
                question=question,
                reason=AbstainReason.model_error,
                detail=f"{e.kind}: {e}",
                retrieved=retrieved,
                warnings=warnings,
                usage=self._usage(before, started),
            )
        usage = self._usage(before, started)

        if not draft.answerable or not draft.claims:
            said = draft.reason.strip() or "it returned no claim and gave no reason"
            return Answer.abstain(
                answer_id=answer_id,
                question=question,
                reason=AbstainReason.out_of_scope,
                detail=f"the model read {len(shown)} passages and said they do not answer "
                f"the question: {said}",
                retrieved=retrieved,
                warnings=warnings,
                usage=usage,
            )

        claims: list[Claim] = []
        seen: set[str] = set()
        for number, drafted in enumerate(draft.claims, start=1):
            statement = drafted.statement.strip()
            if not statement or statement in seen:
                warnings.append(f"draft claim {number} was empty or a repeat and was left out")
                continue
            seen.add(statement)
            quote = drafted.quote.strip()
            evidence: list[Evidence] = []
            if quote:
                if 1 <= drafted.passage <= len(shown):
                    chunk = shown[drafted.passage - 1].chunk
                    evidence.append(
                        Evidence(
                            chunk_id=chunk.chunk_id, document_id=chunk.document_id, quote=quote
                        )
                    )
                else:
                    # The model cited a passage number it was never shown. Keep the quote under
                    # a chunk id that cannot exist, so the verifier calls it what it is: an
                    # invalid citation. Dropping it silently would hide the mistake.
                    evidence.append(
                        Evidence(
                            chunk_id=f"passage-{drafted.passage}-was-not-shown",
                            document_id=UNKNOWN_DOCUMENT,
                            quote=quote,
                        )
                    )
            claims.append(
                Claim(
                    claim_id=stable_id("clm", answer_id, number),
                    statement=statement,
                    evidence=evidence,  # no spans: finding the quote is the verifier's job
                    attributes={"passage": drafted.passage},
                )
            )
        if not claims:
            return Answer.abstain(
                answer_id=answer_id,
                question=question,
                reason=AbstainReason.out_of_scope,
                detail="the model returned only empty claims",
                retrieved=retrieved,
                warnings=warnings,
                usage=usage,
            )
        return Answer.from_claims(
            answer_id=answer_id,
            question=question,
            text=" ".join(c.statement for c in claims),
            claims=claims,
            retrieved=retrieved,
            warnings=warnings,
            usage=usage,
        )
