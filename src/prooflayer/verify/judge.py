"""An OPTIONAL second opinion from a language model, and the prompt it is asked with.

READ THIS FIRST: THE JUDGE IS OFF BY DEFAULT AND HAS FAILED ITS ONE CALIBRATION. With the local
model Qwen 3.5 9B its agreement with the 72 expert labels was kappa 0.562, and 0.70 was the
pass mark written down before the run (`docs/evalbench/JUDGE.md`). So it is not evidence that a
statement is right. What it may do here is narrow, and safe in one direction only:

    A claim the rules call `supported` is shown to the judge. If the judge does not agree, or
    gives no usable answer, the claim drops to `partial`, which means "a person should read
    this". The judge can never raise a verdict, and it is never asked about a claim the rules
    already refused.

So switching it on can only make the engine more cautious. What that caution costs (good
statements held back for review) is a measured question, not an assumption:
`docs/prooflayer/VERIFY.md`.

WHAT LIVES HERE AND WHY. The prompt (`SYSTEM_INTRO`, `build_messages`), the shape of the answer
(`JudgeAnswer`) and the address check (`quote_in_passage`) were written for EvalBench's judge
(`src/evalbench/judge.py`) and moved here word for word in build step 08. EvalBench now imports
them through `src/evalbench/adapters/prooflayer_judge.py`, so there is one copy. The engine
does not import EvalBench. `tests/test_prooflayer_judge.py` pins the sha256 of the prompt and of
the schema: the labels EvalBench published were made with exactly these bytes, and one changed
word here must be a new `JUDGE_PROMPT_VERSION`.

A consequence worth knowing: EvalBench's judge and this second opinion are the SAME judge. A
pipeline that runs with `JudgeVerifier` must not then be graded by EvalBench's judge with the
same model. That would be the judge agreeing with itself.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Literal, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ConfigDict

from prooflayer.models import CheckResult, Chunk, Claim, Evidence, SupportStatus

JUDGE_PROMPT_VERSION = 1
M = TypeVar("M", bound=BaseModel)


# The docstring of this class is SENT TO THE MODEL: Pydantic puts a class docstring into the
# JSON schema as its `description`. It is kept word for word as it was when the published judge
# labels were made, including its mention of `evalbench.llm` (that is where the check it
# talks about lives; the engine does not import it). Do not tidy it up.
class JudgeAnswer(BaseModel):
    """What the model must return. Field order matters: it writes `because` first, so it has
    to say what it compared before it commits to a label.

    No `maxLength` and no `pattern` anywhere: with local Qwen either one silently turns the
    whole schema off (`evalbench.llm.answer_schema` refuses them).
    """

    model_config = ConfigDict(extra="forbid")

    because: str
    label: Literal["supported", "partial", "unsupported", "invalid_citation"]
    reason: Literal[
        "none",
        "negation",
        "background_art",
        "wrong_entity",
        "wrong_number",
        "over_generalised",
        "quote_not_in_passage",
        "other",
    ]


# ---------------------------------------------------------------------------------------
# Is the quote in the passage? Done by code, never asked of the model.
# ---------------------------------------------------------------------------------------

_QUOTE_MARKS = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'", "`": "'"})


def _even_out(text: str) -> str:
    """Remove the differences the guide says do not count: spacing, line breaks, quote marks."""
    return re.sub(r"\s+", " ", text.translate(_QUOTE_MARKS)).strip()


def quote_in_passage(quote: str, passage_text: str | None) -> bool:
    """Guide, question 1. A changed word, number or unit makes this False; spacing does not."""
    if passage_text is None:
        return False
    return _even_out(quote) in _even_out(passage_text)


# ---------------------------------------------------------------------------------------
# Does the quote back the statement? Asked of the model.
# ---------------------------------------------------------------------------------------

SYSTEM_INTRO = (
    "You are a careful labeller. You apply the labelling guide below to ONE support item and "
    "answer in JSON. Follow the guide exactly; its owner rulings are binding. Judge only the "
    "statement, the quote and the cited passage you are given.\n\n"
    "The quote has already been checked by a program and IS in the cited passage, so question 1 "
    "of the guide is settled: do not answer invalid_citation. Answer question 2.\n\n"
    "Write `because` first: one short sentence (at most 30 words) naming what in the statement "
    "the quote does or does not carry. Then `label`, then `reason`. A `supported` label takes "
    "the reason `none`. Every other label takes exactly one reason: the first that applies in "
    "the guide's table, top to bottom.\n\n"
    "===== LABELLING GUIDE =====\n"
)


def build_messages(
    *, statement: str, quote: str, passage_id: str, passage_text: str, guide_text: str
) -> tuple[str, str]:
    """(system text, user text). The system text is the same for every item on purpose: the
    server keeps the guide in its cache, so only the short item text is read each time."""
    system = SYSTEM_INTRO + guide_text.strip() + "\n===== END OF GUIDE ====="
    user = (
        "Support item to label.\n\n"
        f"CITED PASSAGE ({passage_id}):\n{passage_text}\n\n"
        f"QUOTE:\n{quote}\n\n"
        f"STATEMENT:\n{statement}\n\n"
        "Does the quote, read where it stands in the passage, back the whole statement?"
    )
    return system, user


# ---------------------------------------------------------------------------------------
# The second-opinion verifier
# ---------------------------------------------------------------------------------------


@runtime_checkable
class JudgeClient(Protocol):
    """Anything that can answer one question in the shape of a Pydantic model.

    `evalbench.llm.OpenAICompatibleClient` already has this shape, and so will the engine's own
    model client (build step 12). A client that gets nothing usable from the model raises an
    exception; which one is its own business.
    """

    model: str

    def complete(self, system: str, user: str, answer_model: type[M], max_tokens: int) -> M: ...


class _FirstVerifier(Protocol):
    """What `JudgeVerifier` needs from the verifier it stands behind (`interfaces.Verifier`).

    Spelt out here and not imported, so that importing the judge's prompt does not load
    `interfaces.py` and, with it, numpy. EvalBench imports this module for the prompt alone.
    """

    name: str

    def verify(self, claim: Claim, chunks: Mapping[str, Chunk]) -> Claim: ...


class JudgeVerifier:
    """A verifier, then a model's second opinion on what that verifier let through."""

    def __init__(
        self,
        first: _FirstVerifier,
        client: JudgeClient,
        guide_text: str,
        *,
        max_tokens: int = 200,
    ) -> None:
        if not guide_text.strip():
            # The prompt is "apply the guide below". With no guide the model would be judging
            # by a rule nobody wrote down, and no measurement of the judge would apply to it.
            raise ValueError("the judge needs the text of a labelling guide; none was given")
        self.first = first
        self.client = client
        self.guide_text = guide_text
        self.max_tokens = max_tokens
        self.name = f"{first.name}+judge/{JUDGE_PROMPT_VERSION}"

    def verify(self, claim: Claim, chunks: Mapping[str, Chunk]) -> Claim:
        checked = self.first.verify(claim, chunks)
        if checked.support is not SupportStatus.supported:
            # Already refused or held for review. The judge could not make it better (it may
            # never raise a verdict), so asking would cost a model call and change nothing.
            return checked

        said: list[str] = []
        detail = "no quote to show the judge"
        for evidence in self._quotes_to_show(checked, chunks):
            answer = self._ask(checked.statement, evidence, chunks[evidence.chunk_id])
            if isinstance(answer, JudgeAnswer):
                said.append(answer.label)
                detail = f"{self.client.model}: {answer.because.strip()}"[:300]
                if answer.label == "supported":
                    agreed = CheckResult(name="model_judge", passed=True, detail=detail)
                    return checked.with_verdict(
                        SupportStatus.supported,
                        verifier=self.name,
                        checks=[*checked.checks, agreed],
                    )
            else:
                said.append("nothing usable")
                detail = f"{self.client.model}: no answer ({answer})"[:300]

        # No quote that the first verifier accepts was also accepted by the judge.
        refused = CheckResult(name="model_judge", passed=False, detail=detail)
        return checked.with_verdict(
            SupportStatus.partial,
            verifier=self.name,
            checks=[*checked.checks, refused],
            warnings=[f"model judge said {said[-1] if said else 'nothing'}; needs human review"],
        )

    def _quotes_to_show(self, checked: Claim, chunks: Mapping[str, Chunk]) -> list[Evidence]:
        """The quotes that earn `supported` from the first verifier when each stands alone.

        WHY not simply every quote: a claim with two quotes is supported when ONE of them backs
        it. The judge must be shown that one. If it were shown the other quote and liked it,
        the claim would keep `supported` on the strength of a quote the rules had refused.
        """
        found = [e for e in checked.evidence if e.located and e.chunk_id in chunks]
        if len(found) <= 1:
            return found
        alone = []
        for evidence in found:
            single = Claim(
                claim_id=checked.claim_id,
                statement=checked.statement,
                evidence=[evidence],
                attributes=dict(checked.attributes),
            )
            if self.first.verify(single, chunks).support is SupportStatus.supported:
                alone.append(evidence)
        # A first verifier that adds quotes together passes no quote alone: show them all.
        return alone or found

    def _ask(self, statement: str, evidence: Evidence, chunk: Chunk) -> JudgeAnswer | str:
        """The judge's answer, or the text of the error after two tries."""
        system, user = build_messages(
            statement=statement,
            quote=evidence.quote,
            passage_id=evidence.chunk_id,
            passage_text=chunk.text,
            guide_text=self.guide_text,
        )
        # `except Exception` is wide on purpose. The client decides which error it raises (the
        # engine does not know EvalBench's error class and must not import it), and whatever
        # went wrong, the outcome is the same: there is no second opinion. The error text goes
        # into the claim's `model_judge` check, so nothing is hidden.
        try:
            return self.client.complete(system, user, JudgeAnswer, self.max_tokens)
        except Exception:  # noqa: BLE001
            pass
        try:
            # One more try with room to finish: the usual cause is an answer cut off mid-way.
            return self.client.complete(system, user, JudgeAnswer, self.max_tokens * 3)
        except Exception as error:  # noqa: BLE001
            return f"{type(error).__name__}: {error}"
