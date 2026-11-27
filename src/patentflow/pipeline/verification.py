"""Stage 4: evidence verification.

Deterministic checks decide whether a fact may enter a report. An optional model judge can
only *downgrade* a fact (to `partial`, for human review); it can never upgrade one. This keeps
the guarantee simple: every reported fact has a quote that exists character-for-character in
the cited passage, and every number and unit in the statement appears in that quote.

WHERE THE RULES LIVE NOW. The rule code moved to the ProofLayer engine in build step 08, as
version 4: `src/prooflayer/verify/rules.py`. It is version 5 there now (a name or a unit put
in the place of the quote's is `unsupported`; docs/evalbench/CHECKER-V5.md). This module imports every name it used to define,
so `from patentflow.pipeline.verification import check_fact, normalize, VERIFIER_VERSION`
works exactly as before, and there is one copy of the rules, not two.

What stayed here is what only PatentFlow knows:

- `check_fact`: finds the cited passage in a `PatentDocument`, hands the three strings to the
  engine, adds the warnings about the document (excerpt, machine translation, fixture) and
  returns PatentFlow's `Verification`;
- `PROSECUTION_LABEL_WORDS`, `apply_judge` and `find_conflicts`.

A trap: the constants below (`CONTEXT_CHARS`, `FRAMING_WORDS`, ...) are the engine's objects
under a second name. Assigning a new value to one HERE does not change what the engine's
functions read. See `docs/prooflayer/DEBUGGING-NOTES.md`, note 2.
"""

from __future__ import annotations

from types import ModuleType

from patentflow.schemas import (
    CheckResult,
    Conflict,
    ExtractedFact,
    PatentDocument,
    SupportStatus,
    Verification,
)
from prooflayer.verify import rules as _engine_rules

# Every name this module defined before the move, imported back so no caller has to change.
# The names with a leading underscore are here for the same reason: a script or a test may
# have reached for them. `tests/test_verification_moved.py` holds the list.
from prooflayer.verify.rules import (  # noqa: F401  (imported to be importable from here)
    _ABBREVIATION,
    _FORMULA,
    _NEGATION,
    _NUM,
    _ONLY_BEFORE_A_DIGIT,
    _PUBNO,
    _QUOTE_MARKS,
    _SENTENCE_END,
    _SYMBOL,
    _SYMBOL_WORDS,
    _WS,
    CONTEXT_CHARS,
    ELEMENTS,
    FRAMING_WORDS,
    LABEL_WORDS,
    UNITS,
    VERIFIER_VERSION,
    _sentence_ends,
    _term_in,
    content_terms,
    element_symbols,
    formulas,
    normalize,
    numbers,
    quote_context,
    units,
)

# In a prosecution run the document type already says who is speaking, so these words label
# the speaker and need not appear in the quote ("The examiner rejected claims 1-5 ...").
PROSECUTION_LABEL_WORDS_V5 = frozenset(
    {"examiner", "applicant", "applicants", "office", "action", "uspto", "reply", "response"}
)
# Version 6 (rule L): in a file wrapper the numbers of an amendment or a rejection count claims,
# so "Claims 1-30 were canceled" is supported by the listing "1. - 30. (Canceled)". The numbers
# still have to match. The version 5 set is kept so the frozen version 5 rules can be rerun.
PROSECUTION_LABEL_WORDS = PROSECUTION_LABEL_WORDS_V5 | {"claim", "claims"}


def check_fact_with(
    rules: ModuleType,
    fact: ExtractedFact,
    documents: dict[str, PatentDocument],
    statement: str | None = None,
    extra_label_words: frozenset[str] = frozenset(),
) -> Verification:
    """`check_fact`, with the rule code taken from the module handed in.

    WHY this exists: `benchmarks/evalbench/compare_verifier.py` runs a COPY of the engine's
    rule file with one constant changed (a smaller context window, no framing words) to see
    which rule a verdict depends on. The copy is a module object; this function puts
    PatentFlow's part around whichever copy it is given. Everyone else calls `check_fact`.
    """
    statement = statement if statement is not None else fact.statement

    doc = documents.get(fact.publication_number)
    passage = doc.passage(fact.passage_id) if doc else None
    if passage is None or passage.publication_number != fact.publication_number:
        return Verification(
            fact_id=fact.fact_id,
            status=SupportStatus.invalid_citation,
            checks=[
                CheckResult(
                    name="citation_exists",
                    passed=False,
                    detail=f"passage {fact.passage_id!r} is not in "
                    f"{fact.publication_number} as retrieved in this run",
                )
            ],
            warnings=[],
        )

    result = rules.check_support(statement, fact.quote, passage.text, extra_label_words)

    # The engine has its own CheckResult and SupportStatus classes with the same fields and the
    # same values. They are copied into PatentFlow's classes so that a `Verification` holds
    # what it always held and is saved and shown exactly as before.
    checks = [CheckResult(name="citation_exists", passed=True, detail=fact.passage_id)]
    checks += [CheckResult(name=c.name, passed=c.passed, detail=c.detail) for c in result.checks]
    warnings = list(result.warnings)
    if passage.partial:
        warnings.append("source passage is an excerpt, not the full section")
    if doc.machine_translation:
        warnings.append("source text is a machine translation")
    if doc.is_fixture:
        warnings.append("source is an offline fixture, not a live retrieval")
    return Verification(
        fact_id=fact.fact_id,
        status=SupportStatus(result.status.value),
        checks=checks,
        warnings=warnings,
    )


def check_fact(
    fact: ExtractedFact,
    documents: dict[str, PatentDocument],
    statement: str | None = None,
    extra_label_words: frozenset[str] = frozenset(),
) -> Verification:
    return check_fact_with(_engine_rules, fact, documents, statement, extra_label_words)


def apply_judge(v: Verification, verdict: str, reason: str, judge_name: str) -> Verification:
    """A model judge may downgrade `supported` to `partial`, never upgrade."""
    v = v.model_copy(deep=True)
    v.judge = f"{judge_name}: {verdict}"
    v.checks.append(
        CheckResult(name="model_judge", passed=verdict == "supported", detail=reason[:300])
    )
    if v.status == SupportStatus.supported and verdict in ("partial", "unsupported"):
        v.status = SupportStatus.partial
        v.warnings.append(f"model judge said {verdict}; needs human review")
    return v


# ------------------------------------------------------------------ conflicts


def _range(value: str | None) -> tuple[float, float] | None:
    nums = [float(n) for n in numbers(value or "")]
    return (min(nums), max(nums)) if nums else None


def find_conflicts(facts: list[ExtractedFact]) -> list[Conflict]:
    """Same document, same labelled property, non-overlapping numeric values."""
    groups: dict[tuple[str, str], list[ExtractedFact]] = {}
    for f in facts:
        if not f.value or ":" not in f.statement:
            continue
        label = f.statement.split(":", 1)[0].strip().lower()
        groups.setdefault((f.publication_number, label), []).append(f)
    out = []
    for (pn, label), fs in groups.items():
        ranges = [(f, _range(f.value)) for f in fs]
        ranges = [(f, r) for f, r in ranges if r]
        for i in range(len(ranges)):
            for j in range(i + 1, len(ranges)):
                (fa, ra), (fb, rb) = ranges[i], ranges[j]
                if ra[1] < rb[0] or rb[1] < ra[0]:
                    out.append(
                        Conflict(
                            publication_number=pn,
                            category=fa.category,
                            fact_ids=[fa.fact_id, fb.fact_id],
                            detail=f"'{label}' given as {fa.value} and as {fb.value}; "
                            "may be different embodiments, check context",
                        )
                    )
    return out
