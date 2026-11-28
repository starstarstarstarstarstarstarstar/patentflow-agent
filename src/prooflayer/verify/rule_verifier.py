"""The rule-based checker behind the engine's `Verifier` interface.

`rules.check_support` works on three plain strings. This class does the part around it that
the engine's data model needs:

1. finds the chunk each quote says it comes from (an unknown chunk is an `invalid_citation`);
2. runs the rules on the statement, the quote and the chunk's text;
3. places each quote that was found on the page (`Chunk.locate`), so a reader can be shown
   the exact characters;
4. returns a new `Claim` with the verdict, the checks and the located evidence.

It never trusts a position that came in with the claim. The model that drafted the claim
returns quotes; where they are is worked out here, from the stored text, or not at all.

SEVERAL QUOTES FOR ONE STATEMENT. PatentFlow's facts have exactly one quote, and every measured
figure for this checker is on one-quote items. A `Claim` may carry several. The rule chosen
here is the strict one: each quote is checked ALONE, and the claim gets the best verdict any
single quote earns. Numbers are NOT pooled across quotes: a statement "5 g at 300 °C" with one
quote holding "5 g" and another holding "300 °C" is `unsupported`. Pooling would be a new,
looser rule that nobody has measured. `docs/DECISIONS.md` entry 7.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

from prooflayer.models import (
    _SUPPORT_ORDER,
    CheckResult,
    Chunk,
    Claim,
    Evidence,
    SourceSpan,
    SupportStatus,
)
from prooflayer.verify.locate import find_quote_pieces
from prooflayer.verify.rules import VERIFIER_VERSION, check_support

WHOLE_CHUNK_WARNING = (
    "the quote is in the chunk but its exact place could not be worked out; "
    "the whole chunk is marked"
)


class EvidenceVerdict(NamedTuple):
    """What the rules say about one quote of a claim, with the quote placed if it was found."""

    status: SupportStatus
    checks: list[CheckResult]
    warnings: list[str]
    evidence: Evidence


class RuleVerifier:
    """`Verifier` by rules: no model, no network, the same answer every time."""

    name = f"rules/{VERIFIER_VERSION}"

    def __init__(self, extra_label_words: frozenset[str] = frozenset()) -> None:
        # Words that label a statement without being content in THIS application, on top of
        # the engine's own list. PatentFlow passes "examiner", "applicant", ... for
        # prosecution documents, where the document type already says who is speaking.
        self.extra_label_words = frozenset(extra_label_words)

    def check_evidence(
        self, statement: str, evidence: Evidence, chunks: Mapping[str, Chunk]
    ) -> EvidenceVerdict:
        """One quote, checked alone."""
        unplaced = Evidence(
            chunk_id=evidence.chunk_id,
            document_id=evidence.document_id,
            quote=evidence.quote,
            spans=[],  # whatever came in is dropped; see the module docstring
        )
        chunk = chunks.get(evidence.chunk_id)
        if chunk is None:
            problem = f"chunk {evidence.chunk_id!r} is not among the chunks this claim may cite"
        elif chunk.document_id != evidence.document_id:
            problem = (
                f"chunk {evidence.chunk_id!r} belongs to document {chunk.document_id!r}, "
                f"the evidence names {evidence.document_id!r}"
            )
        else:
            problem = ""
        if chunk is None or problem:
            check = CheckResult(name="citation_exists", passed=False, detail=problem)
            return EvidenceVerdict(SupportStatus.invalid_citation, [check], [], unplaced)

        result = check_support(
            statement, evidence.quote, chunk.text, extra_label_words=self.extra_label_words
        )
        checks = [
            CheckResult(name="citation_exists", passed=True, detail=evidence.chunk_id),
            *result.checks,
        ]
        warnings = list(result.warnings)
        if not result.quote_found:
            return EvidenceVerdict(result.status, checks, warnings, unplaced)

        places = find_quote_pieces(chunk.text, evidence.quote)
        spans: list[SourceSpan]
        if places is None:
            spans = list(chunk.spans)
            warnings.append(WHOLE_CHUNK_WARNING)
        else:
            # A quote joined from pieces (rule S) gets one span per piece, so the page marks
            # exactly the words quoted and not the text left out between them.
            spans = [span for place in places for span in chunk.locate(*place)]
        placed = Evidence(
            chunk_id=evidence.chunk_id,
            document_id=evidence.document_id,
            quote=evidence.quote,
            spans=spans,
        )
        return EvidenceVerdict(result.status, checks, warnings, placed)

    def verify(self, claim: Claim, chunks: Mapping[str, Chunk]) -> Claim:
        if not claim.evidence:
            # A statement with no quote has shown nothing. That is `unsupported`, not
            # `invalid_citation`: there is no citation to be invalid.
            nothing = CheckResult(
                name="has_evidence", passed=False, detail="the claim offers no quote"
            )
            return claim.with_verdict(
                SupportStatus.unsupported, verifier=self.name, checks=[nothing]
            )

        verdicts = [self.check_evidence(claim.statement, e, chunks) for e in claim.evidence]
        # The best verdict wins; between equals, the quote that comes first.
        best = max(
            range(len(verdicts)),
            key=lambda i: (_SUPPORT_ORDER.index(verdicts[i].status), -i),
        )
        decided = verdicts[best]
        checks = list(decided.checks)
        if len(verdicts) > 1:
            each = ", ".join(f"quote {i + 1}: {v.status.value}" for i, v in enumerate(verdicts))
            checks.insert(
                0,
                CheckResult(
                    name="evidence_used",
                    passed=True,
                    detail=f"quote {best + 1} of {len(verdicts)} decides ({each}); each quote "
                    "is checked alone, nothing is added up across quotes",
                ),
            )
        return claim.with_verdict(
            decided.status,
            verifier=self.name,
            checks=checks,
            warnings=decided.warnings,
            evidence=[v.evidence for v in verdicts],
        )
