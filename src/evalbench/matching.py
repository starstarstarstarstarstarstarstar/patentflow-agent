"""Required-fact matching by rule: did a system's answer contain a fact the question requires?

No model is asked. The rule (docs/evalbench/SPEC.md, decision 7) is:

    an emitted claim matches a required fact when
      1. it cites one of the fact's evidence passages (same document, same passage), AND
      2. its STATEMENT contains every key value and every key term of the fact,
         after numbers, units and spacing have been written the same way on both sides.

Why the statement and not the quote: the statement is what the system asserts. A claim that
says "dried at 80 °C" while quoting a passage that says "90° C." has copied the right sentence
and reported the wrong fact. The rule is strict on purpose, and it is NOT yet a validated
measure: the expert has to audit its false positives and false negatives first. To make that
audit possible every decision is returned in detail: which key was found where, which claims
came close and why they were refused.

Known limits of the normaliser (each is a possible false negative, never silently "fixed"):
a range written two ways ("2 to 3 hours" / "2-3 h"), a synonym or abbreviation of a term
("TMC" for "trimesoyl chloride"), a unit conversion (60 minutes / 1 hour), "% by volume".
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from evalbench.adapters.base import CitedClaim
from evalbench.schema import QuestionItem, RequiredFact

# ---------------------------------------------------------------------------------------
# Normalising: write the same value the same way
# ---------------------------------------------------------------------------------------

_DASHES = re.compile(r"[‐‑‒–—−]")  # hyphens, dashes, minus sign
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")  # the comma in 1,000
_BARE_DECIMAL = re.compile(r"(?<![\d.])\.(?=\d)")  # the dot in ".5"
_DECIMAL = re.compile(r"\d+\.\d+")

# (pattern, replacement). Order matters: the degree rules run before the spacing rule.
# Unit WORDS are only rewritten straight after a digit, so "the second layer" stays as it is.
_UNIT_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<=\d)\s*(?:degrees?|deg\.?)\s*(?:celsius|centigrade|c)\b\.?", re.I), "°C"),
    (re.compile(r"(?<=\d)\s*(?:degrees?|deg\.?)\s*(?:fahrenheit|f)\b\.?", re.I), "°F"),
    # The corpus prints "90° C." (degree sign, space, C, full stop). All of these become "°C".
    (re.compile(r"°\s*(?:celsius|centigrade|c)\b\.?", re.I), "°C"),
    (re.compile(r"°\s*(?:fahrenheit|f)\b\.?", re.I), "°F"),
    (re.compile(r"(?<=\d)\s*(?:percent|per\s+cent)\b", re.I), "%"),
    (re.compile(r"%\s*by\s+(?:weight|wt\.?|mass)\b", re.I), "wt%"),
    (re.compile(r"\b(?:wt\.?|weight)\s*%", re.I), "wt%"),
    (re.compile(r"(?<=\d)\s*(?:hours?|hrs?)\b", re.I), "h"),
    (re.compile(r"(?<=\d)\s*(?:minutes?|mins?)\b", re.I), "min"),
    (re.compile(r"(?<=\d)\s*(?:seconds?|secs?)\b", re.I), "s"),
)
_SPACE = re.compile(r"\s+")
_NUMBER_THEN_UNIT = re.compile(r"(?<=\d) (?=[%°μa-zA-Z])")  # the space in "5 min", "90 °C"


def _trim_decimal(match: re.Match[str]) -> str:
    whole, _, fraction = match.group().partition(".")
    fraction = fraction.rstrip("0")
    return f"{whole}.{fraction}" if fraction else whole


def normalise(text: str, *, fold_case: bool) -> str:
    """Rewrite `text` so that two spellings of one value become the same characters.

    `fold_case=True` (for key terms) also lower-cases everything. Key values keep their case,
    because in a unit the case is the meaning: "5 M" is a concentration, "5 m" is a length.

    Examples, all with fold_case=False:
        "90° C."            -> "90°C"
        "90 degrees Celsius"-> "90°C"
        "1,000 hours"       -> "1000h"
        "0.50 % by weight"  -> "0.5wt%"
        "−45"  (minus sign) -> "-45"
    """
    # NFKC folds look-alike characters: the micro sign and the Greek mu, a no-break space and
    # a space, the single character "℃" and the two characters "°C".
    out = unicodedata.normalize("NFKC", text)
    out = _DASHES.sub("-", out)
    out = _THOUSANDS.sub("", out)
    out = _BARE_DECIMAL.sub("0.", out)
    out = _DECIMAL.sub(_trim_decimal, out)
    for pattern, replacement in _UNIT_RULES:
        out = pattern.sub(replacement, out)
    out = _SPACE.sub(" ", out).strip()
    out = _NUMBER_THEN_UNIT.sub("", out)
    out = out.replace(" %", "%")
    return out.lower() if fold_case else out


def _left_ok(hay: str, start: int, needle: str) -> bool:
    """May `needle` begin at `start`, or is it the tail of something longer?"""
    first = needle[0]
    if not first.isalnum() or start == 0:
        return True
    before = hay[start - 1]
    if first.isalpha():
        # "amine" must not match inside "diamine". A digit before a letter is fine: after
        # normalising, "example 1 the membrane" reads "example 1the membrane", and "the" is
        # still the start of a word there.
        return not before.isalpha()
    if before.isalnum():
        return False  # "90" inside "190"
    if first.isdigit():
        # "5" must not match inside "10.5" or "1,5": the digits before the mark belong to it.
        if before in ".," and start >= 2 and hay[start - 2].isdigit():
            return False
        # A minus sign is part of the number: "45" is not "-45". A hyphen BETWEEN two numbers
        # ("40-45") is a range, and there the 45 is really 45.
        if before == "-" and (start == 1 or not hay[start - 2].isalnum()):
            return False
    return True


def _right_ok(hay: str, end: int, needle: str, plural_ok: bool) -> bool:
    """May `needle` stop at `end`, or does the text carry on with more of the same word?"""
    last = needle[-1]
    if not last.isalnum() or end == len(hay):
        return True
    after = hay[end]
    if last.isdigit():
        # A unit glued on after normalising ("5" then "min") is fine; more digits are not.
        if after.isdigit():
            return False
        return not (after in ".," and end + 1 < len(hay) and hay[end + 1].isdigit())
    if not after.isalnum():
        return True
    if plural_ok:
        # A key term also matches its plain plural: "membrane" in "membranes".
        for ending in ("s", "es"):
            stop = end + len(ending)
            if hay.startswith(ending, end) and (stop == len(hay) or not hay[stop].isalnum()):
                return True
    return False


def contains(hay: str, needle: str, *, plural_ok: bool = False) -> bool:
    """Is `needle` in `hay` as a whole value or whole word? Both must already be normalised."""
    if not needle:
        return False
    start = hay.find(needle)
    while start != -1:
        end = start + len(needle)
        if _left_ok(hay, start, needle) and _right_ok(hay, end, needle, plural_ok):
            return True
        start = hay.find(needle, start + 1)
    return False


def has_term(text: str, term: str) -> bool:
    """Key terms: upper and lower case are the same; a plain plural counts."""
    return contains(
        normalise(text, fold_case=True), normalise(term, fold_case=True), plural_ok=True
    )


def has_value(text: str, value: str) -> bool:
    """Key values: number and unit must both be there, case kept."""
    return contains(normalise(text, fold_case=False), normalise(value, fold_case=False))


# ---------------------------------------------------------------------------------------
# Matching claims to required facts
# ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class KeyCheck:
    kind: str  # "term" or "value"
    key: str
    in_statement: bool
    in_quote: bool


@dataclass(frozen=True)
class ClaimCheck:
    """One claim held against one required fact."""

    claim_index: int  # position of the claim in the list that was passed in
    cites_evidence: bool
    keys: tuple[KeyCheck, ...]
    matched: bool

    @property
    def missing_in_statement(self) -> tuple[str, ...]:
        return tuple(k.key for k in self.keys if not k.in_statement)

    @property
    def all_in_statement(self) -> bool:
        return all(k.in_statement for k in self.keys)

    @property
    def all_in_statement_or_quote(self) -> bool:
        return all(k.in_statement or k.in_quote for k in self.keys)


# Why a claim that did NOT match is still worth a human look.
KEYS_ONLY_IN_QUOTE = "right_passage_keys_only_in_quote"  # the statement left a key out
KEYS_MISSING = "right_passage_keys_missing"  # right passage, a key is nowhere in the claim
OTHER_PASSAGE = "keys_present_other_passage"  # says the fact, cites a different passage


@dataclass(frozen=True)
class NearMiss:
    claim_index: int
    kind: str
    missing_keys: tuple[str, ...]  # keys not found in the statement


@dataclass(frozen=True)
class FactMatch:
    question_id: str
    fact_id: str
    # A fact with no key term and no key value gives the rule nothing to look for. Calling
    # every claim on its passage a match would be a guess, so such a fact is left unscored.
    matchable: bool
    matched: bool | None  # None when not matchable
    matched_by: tuple[int, ...]  # claim indexes
    near_misses: tuple[NearMiss, ...]


def check_claim(fact: RequiredFact, claim: CitedClaim, claim_index: int) -> ClaimCheck:
    cites = any(
        ev.doc_id == claim.doc_id and ev.passage_id == claim.passage_id for ev in fact.evidence
    )
    keys = tuple(
        KeyCheck("term", t, has_term(claim.statement, t), has_term(claim.quote, t))
        for t in fact.key_terms
    ) + tuple(
        KeyCheck("value", v, has_value(claim.statement, v), has_value(claim.quote, v))
        for v in fact.key_values
    )
    matched = bool(keys) and cites and all(k.in_statement for k in keys)
    return ClaimCheck(claim_index, cites, keys, matched)


def match_fact(question_id: str, fact: RequiredFact, claims: Sequence[CitedClaim]) -> FactMatch:
    if not fact.key_terms and not fact.key_values:
        return FactMatch(question_id, fact.fact_id, False, None, (), ())
    matched_by: list[int] = []
    near: list[NearMiss] = []
    for i, claim in enumerate(claims):
        check = check_claim(fact, claim, i)
        if check.matched:
            matched_by.append(i)
        elif check.cites_evidence:
            kind = KEYS_ONLY_IN_QUOTE if check.all_in_statement_or_quote else KEYS_MISSING
            near.append(NearMiss(i, kind, check.missing_in_statement))
        elif check.all_in_statement:
            near.append(NearMiss(i, OTHER_PASSAGE, ()))
    return FactMatch(
        question_id, fact.fact_id, True, bool(matched_by), tuple(matched_by), tuple(near)
    )


def match_question(question: QuestionItem, claims: Sequence[CitedClaim]) -> list[FactMatch]:
    """One `FactMatch` per required fact of the question, in the question's own order.

    Pass the claims the system would put in its report (`reported_claims`) to score an answer;
    pass all of them to see what the system found but held back.
    """
    return [match_fact(question.item_id, f, claims) for f in question.required_facts]


def reported_claims(claims: Sequence[CitedClaim]) -> list[CitedClaim]:
    return [c for c in claims if c.reported]


@dataclass(frozen=True)
class FactRecall:
    facts: int
    matchable: int
    matched: int
    recall: float | None  # matched / matchable; None when no fact can be matched by rule
    unmatchable_fact_ids: tuple[str, ...]


def fact_recall(matches: Sequence[FactMatch]) -> FactRecall:
    matchable = [m for m in matches if m.matchable]
    matched = sum(1 for m in matchable if m.matched)
    return FactRecall(
        facts=len(matches),
        matchable=len(matchable),
        matched=matched,
        # None, not 0: "nothing could be measured" is a different statement from "found nothing".
        recall=matched / len(matchable) if matchable else None,
        unmatchable_fact_ids=tuple(
            f"{m.question_id}/{m.fact_id}" for m in matches if not m.matchable
        ),
    )
