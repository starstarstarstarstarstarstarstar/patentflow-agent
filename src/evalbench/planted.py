"""Plant ONE fault of a known kind into a sentence, by plain rules.

Why this exists. A support item asks "does this quote back this statement?". The honest answer
normally needs a person. There is one case where it does not: when the statement was MADE from
the quote by a known change.

    quote      "The film was annealed for 30 minutes in air."
    clean      the same sentence, word for word        -> the quote backs it
    fault      "...annealed for 31 minutes in air."    -> the quote does not back it

Nobody judged anything: which item is clean and which carries a fault is known BY CONSTRUCTION.
That is weaker than an expert label (the sentences are easy, the faults are of five kinds only)
and it must never be printed as one. It is also something an expert label cannot give: a
dataset of any size, for any kind of document, with no labeller.

Five kinds of fault:

    number            one number becomes another number
    unit              the unit after a number becomes another unit
    entity            one name becomes another name from the same document
    negation          "is" becomes "is not", or "is not" becomes "is"
    added_condition   a condition the quote never states is added at the end

Everything here is a pure function of its arguments. No model, no clock, no random numbers:
the same sentence gives the same fault on every machine. Where a choice has to look arbitrary
(which sentences of a paper to use) the caller ranks by `stable_rank`, a checksum.

Nothing in this file knows what a patent or a paper is.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from typing import NamedTuple

FAULT_KINDS = ("number", "unit", "entity", "negation", "added_condition")


class Planted(NamedTuple):
    """A statement with one planted fault, and exactly what was changed."""

    statement: str
    kind: str
    changed_from: str  # the words taken out ("" when words were only added)
    changed_to: str  # the words put in ("" when words were only taken out)


def stable_rank(seed: str, text: str) -> int:
    """A number that depends only on `seed` and `text`. Sorting by it is a repeatable shuffle.

    Python's own `hash()` changes from one run to the next (on purpose, for safety), so it
    cannot be used to choose items. A checksum never changes.
    """
    return int.from_bytes(hashlib.sha256(f"{seed}\n{text}".encode()).digest()[:8], "big")


# ------------------------------------------------------------------------------- number

# A number that is part of what the sentence says. The parts before and after it rule out:
#   H2O, x2, v1.5   (a letter or a dot in front)
#   [12], [3, 4]    (reference numbers in square brackets)
#   (5)             (an equation number)
#   10-fold, 3D     (a letter or a hyphen behind)
_NUMBER = re.compile(r"(?<![\w.\[(,\-−–/^])(?<!- )\d+(?:\.\d+)?(?![\w\])]|[.,]\d|-\w)")
# Everything between square brackets is a list of references: "[11, 40, 47]", "[1, 11-13]".
# A pattern that looks at the one character in front of a number cannot know that 40 is inside
# a bracket (in front of it is a space), so the brackets are found first, as stretches.
_SQUARE_BRACKETS = re.compile(r"\[[^\]]*\]")
# "Fig. 3", "Table 2", "Eq. 5", "Section 4": the number points somewhere, it states nothing.
_POINTER = re.compile(
    r"(?:Figs?|Figures?|Tables?|Tabs?|Eqs?|Equations?|Sections?|Secs?|Refs?|Chapters?|Steps?|"
    r"Theorems?|Lemmas?|Propositions?|Corollar(?:y|ies)|Definitions?|Remarks?|Examples?|"
    r"Appendix|Algorithms?|Cases?)\.?\s*$",
    re.I,
)


def _is_year(text: str) -> bool:
    return len(text) == 4 and text[:2] in ("19", "20")


def _bump(number: str) -> str:
    """Another number with the same count of digits: the last digit goes up, or down from 9."""
    last = int(number[-1])
    return number[:-1] + str(last + 1 if last < 9 else last - 1)


def plant_number(sentence: str) -> Planted | None:
    present = {m.group() for m in re.finditer(r"\d+(?:\.\d+)?", sentence)}
    references = [m.span() for m in _SQUARE_BRACKETS.finditer(sentence)]
    for found in _NUMBER.finditer(sentence):
        old = found.group()
        if _is_year(old) or _POINTER.search(sentence[: found.start()]):
            continue
        if any(start < found.start() < end for start, end in references):
            continue
        new = _bump(old)
        if new in present:
            # The new number is already in the sentence. A checker that only asks "is this
            # number somewhere in the quote?" would pass the fault for a silly reason.
            continue
        statement = sentence[: found.start()] + new + sentence[found.end() :]
        return Planted(statement, "number", old, new)
    return None


# --------------------------------------------------------------------------------- unit

# Each unit and the unit it is swapped for. Always a DIFFERENT quantity or size, never a
# second spelling of the same one ("h" never becomes "hours").
UNIT_SWAPS = {
    "nm": "μm",
    "μm": "nm",
    "µm": "nm",
    "mm": "cm",
    "cm": "mm",
    "km": "cm",
    "meV": "eV",
    "eV": "meV",
    "keV": "MeV",
    "MeV": "keV",
    "GeV": "MeV",
    "°C": "K",
    "K": "°C",
    "ms": "s",
    "s": "ms",
    "min": "h",
    "h": "min",
    "Hz": "kHz",
    "kHz": "MHz",
    "MHz": "GHz",
    "GHz": "MHz",
    "kPa": "MPa",
    "MPa": "GPa",
    "GPa": "MPa",
    "mg": "kg",
    "kg": "mg",
    "g": "kg",
    "mL": "L",
    "mM": "μM",
    "μM": "nM",
    "nM": "μM",
    "mT": "T",
    "T": "mT",
    "mV": "V",
    "V": "mV",
    "kW": "W",
    "W": "kW",
    "%": " ppm",
    "seconds": "minutes",
    "minutes": "seconds",
    "hours": "days",
    "days": "hours",
    "weeks": "days",
    "months": "years",
    "years": "months",
}
# Longest first, so "meV" is tried before "eV" and "ms" before "s".
_UNIT_NAMES = "|".join(re.escape(u) for u in sorted(UNIT_SWAPS, key=len, reverse=True))
# A number that stands alone, at most one space, a unit, and then the unit must END: a space,
# a comma, a closing bracket, or the full stop that ends the sentence.
#   "2020 W. Smith"  fails the last part: the dot after W is not at the end, so W is an
#                    initial and not watts.
#   "GPT-4V"         fails the first part: the 4 hangs on a name by a hyphen, V is not volts.
_UNIT = re.compile(rf"(?<![\w\-.])\d+(?:\.\d+)?(\s?)({_UNIT_NAMES})(?=[\s,;)]|\.$|$)")


def plant_unit(sentence: str) -> Planted | None:
    found = None
    for match in _UNIT.finditer(sentence):
        space, unit = match.group(1), match.group(2)
        # One letter is a weak sign of a unit: "202K video clips" means 202 thousand. With a
        # space in front ("202 K") it is the way a unit is printed, so only that form counts.
        if len(unit) > 1 or unit == "%" or space:
            found = match
            break
    if found is None:
        return None
    old = found.group(2)
    new = UNIT_SWAPS[old]
    statement = sentence[: found.start(2)] + new.lstrip() + sentence[found.end(2) :]
    if old == "%":
        # "95%" is written without a space, "95 ppm" with one.
        statement = sentence[: found.start(1)] + new + sentence[found.end() :]
    return Planted(statement, "unit", old, new.strip())


# ------------------------------------------------------------------------------- entity

# A "name" here is a word with at least two capital letters: DFT, LLM, BaZrS3, RURA-Net is
# cut at the hyphen. It is a rule a script can apply, not a definition of what a name is.
_ENTITY = re.compile(r"(?<![\w\-])[A-Z][A-Za-z0-9]*[A-Z][A-Za-z0-9]*(?![\w\-])")
# Two capitals but not a name: Roman numerals (Table II) and words printed in capitals.
_NOT_AN_ENTITY = re.compile(r"^(?:[IVXLC]+|TABLE|FIG|FIGURE|AND|THE|OF|IN)$")


def find_entities(text: str) -> list[str]:
    """Names in the text, each once, in the order they first appear."""
    seen: dict[str, None] = {}
    for found in _ENTITY.finditer(text):
        name = found.group()
        if 2 <= len(name) <= 12 and not _NOT_AN_ENTITY.match(name):
            seen.setdefault(name, None)
    return list(seen)


def plant_entity(sentence: str, entities: Sequence[str]) -> Planted | None:
    """Swap the first name in the sentence for the next name of the document's list."""
    names = list(entities)
    inside = [n for n in find_entities(sentence) if n in names]
    if not inside:
        return None
    old = inside[0]
    start = names.index(old)
    # The next name in the list, going round, that the sentence does not already hold.
    for step in range(1, len(names)):
        new = names[(start + step) % len(names)]
        if new not in sentence:
            pattern = re.compile(rf"(?<![\w\-]){re.escape(old)}(?![\w\-])")
            return Planted(pattern.sub(new, sentence), "entity", old, new)
    return None


# ----------------------------------------------------------------------------- negation

_VERBS = "is|are|was|were|can|could|will|would|should|may|must"
_HAS_NOT = re.compile(rf"\b({_VERBS}) not\b")
_CANNOT = re.compile(r"\bcannot\b")
_CAN_TAKE_NOT = re.compile(r"\b(is|are|was|were|can|will|should|must)\b(?= [a-z])")
_OTHER_NEGATION = re.compile(
    r"\b(not|no|never|neither|nor|without|cannot|none|nothing|hardly|rarely|unless)\b|n't", re.I
)


def plant_negation(sentence: str) -> Planted | None:
    """Turn the sentence into its opposite: take one "not" out, or put one in."""
    found = _HAS_NOT.search(sentence)
    if found is not None:
        verb = found.group(1)
        return Planted(
            sentence[: found.start()] + verb + sentence[found.end() :],
            "negation",
            f"{verb} not",
            verb,
        )
    found = _CANNOT.search(sentence)
    if found is not None:
        statement = sentence[: found.start()] + "can" + sentence[found.end() :]
        return Planted(statement, "negation", "cannot", "can")
    if _OTHER_NEGATION.search(sentence):
        # "never", "without", "no": adding "not" beside one of these makes a double negative,
        # and nobody can say by rule what that sentence then claims.
        return None
    found = _CAN_TAKE_NOT.search(sentence)
    if found is None:
        return None
    verb = found.group(1)
    statement = sentence[: found.end()] + " not" + sentence[found.end() :]
    return Planted(statement, "negation", verb, f"{verb} not")


# ---------------------------------------------------------------------- added condition

# Clauses that narrow a claim. Even places hold a clause WITH a number, odd places one
# WITHOUT: a checker that only compares numbers can catch the first sort and not the second,
# and the result table shows the two apart.
CONDITIONS = (
    "only when the temperature is below 10 K",
    "only in the absence of an external field",
    "provided that the sample holds more than 500 units",
    "only under periodic boundary conditions",
    "only for pressures above 3 GPa",
    "provided that the two groups are of equal size",
)


def plant_condition(sentence: str, pick: int = 0) -> Planted | None:
    if not sentence.endswith("."):
        return None
    clause = CONDITIONS[pick % len(CONDITIONS)]
    return Planted(f"{sentence[:-1]}, {clause}.", "added_condition", "", clause)


def condition_has_number(clause: str) -> bool:
    return any(ch.isdigit() for ch in clause)


# ------------------------------------------------------------------------------ one door


def plant(
    kind: str, sentence: str, *, entities: Sequence[str] = (), pick: int = 0
) -> Planted | None:
    """Plant one fault of `kind`, or return None when the sentence has nothing to change.

    None is a normal answer, not an error: a sentence with no number cannot carry a number
    fault. `entities` is needed for "entity" only, `pick` for "added_condition" only.
    """
    if kind == "number":
        return plant_number(sentence)
    if kind == "unit":
        return plant_unit(sentence)
    if kind == "entity":
        return plant_entity(sentence, entities)
    if kind == "negation":
        return plant_negation(sentence)
    if kind == "added_condition":
        return plant_condition(sentence, pick)
    raise ValueError(f"unknown fault kind {kind!r}; the kinds are {', '.join(FAULT_KINDS)}")


# ---------------------------------------------------------------------------- sentences

MIN_CHARS, MAX_CHARS, MIN_WORDS = 60, 320, 9
# A sentence starts at a capital letter, at the start of a line or after ". ", and runs to the
# next full stop that is followed by a space and a capital, or by the end of the line.
_SENTENCE = re.compile(r"(?:(?<=^)|(?<=\n)|(?<=[.!?] ))[A-Z][^\n]*?\.(?=\s+[A-Z]|\s*$|\s*\n)", re.M)
# A full stop after one of these does not end a sentence.
_ABBREVIATION = re.compile(
    r"(?:\b(?:Figs?|Eqs?|Refs?|Secs?|Tabs?|al|vs|cf|resp|approx|No|Dr|Prof|e\.g|i\.e|etc)|"
    r"\b[A-Z])\.$"
)
_INITIAL = re.compile(r"\b[A-Z]\.")
_NOT_PROSE = re.compile(r"https?:|www\.|@|arXiv|doi|©|\bet al\b", re.I)
# "Table 3: Prediction performance when ...": the words under a table or a figure. They read
# like a sentence and say nothing on their own.
_CAPTION = re.compile(r"^(?:Table|Figure|Fig\.?|Algorithm|Scheme|Chart)\s*\d+\s*[:.|]", re.I)
_PLAIN = re.compile(r"[A-Za-z0-9 ,.;:()'\"%\-/]")
_BRACKETS = {"(": ")", "[": "]", "{": "}"}


def _balanced(text: str) -> bool:
    return all(text.count(a) == text.count(b) for a, b in _BRACKETS.items())


def _is_prose(sentence: str) -> bool:
    """Is this a sentence a person could judge? Each line is a reason one is dropped."""
    words = sentence.split()
    letters = sum(ch.isalpha() and ch.isascii() for ch in sentence)
    lone = sum(1 for w in words if len(w.strip(",.;:()")) == 1 and w.strip(",.;:()") not in "aAI")
    return (
        MIN_CHARS <= len(sentence) <= MAX_CHARS
        and len(words) >= MIN_WORDS
        and letters / len(sentence) >= 0.72  # mostly words: a formula in pieces is not
        and len(_PLAIN.findall(sentence)) / len(sentence) >= 0.97  # few odd characters
        and lone <= 2  # "x y z k f g": letters standing alone are formula debris
        and len(_INITIAL.findall(sentence)) < 2  # "J. K. Smith": an entry of a reference list
        and not _NOT_PROSE.search(sentence)
        and not _CAPTION.match(sentence)
        and _balanced(sentence)  # an open bracket that never closes: the sentence was cut
    )


def sentences(text: str) -> list[tuple[int, int]]:
    """Where the usable sentences of `text` are, as (start, end) so `text[start:end]` is exact.

    Positions and not strings on purpose: a quote must be found in its passage character for
    character, and a piece cut out by position cannot differ from its source.
    """
    out: list[tuple[int, int]] = []
    position = 0
    while True:
        found = _SENTENCE.search(text, position)
        if found is None:
            return out
        start, end = found.span()
        # "see Fig. 2 for details." : the first full stop found belongs to "Fig.", so keep
        # going to the next one that really ends the sentence.
        while _ABBREVIATION.search(text[start:end]):
            more = re.compile(r"[^\n]*?\.(?=\s+[A-Z]|\s*$|\s*\n)", re.M).match(text, end)
            if more is None or more.end() == end:
                break
            end = more.end()
        sentence = text[start:end]
        if not _ABBREVIATION.search(sentence) and _is_prose(sentence):
            out.append((start, end))
        position = max(end, start + 1)
