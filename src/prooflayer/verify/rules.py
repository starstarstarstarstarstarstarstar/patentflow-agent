"""The rule-based support checker, version 7: does a quote back a statement?

Deterministic checks decide whether a statement may be shown as supported. The guarantee is
simple on purpose: a supported statement has a quote that exists character for character in
the cited text (after spacing and typography are evened out), and every number, unit and
formula of the statement appears in that quote or, for a formula, in the sentence around it.
Since version 5 there is one more check: where the statement follows the quote word for word
and exchanges exactly ONE word, that word may not be a name, and it may not be the word right
after a number (see `exchanged_words`).
Since version 7 (owner ruling 2026-11-28, guide 1.1) a quote may also be found once a last
punctuation mark the model added is dropped (rule T), or as 2 to 3 verbatim pieces of the
passage in its order, the text left out between them limiting nothing (rule S, `splice_pieces`).
And a quote the passage introduces as earlier work, cited by a statement that names no source,
is `partial` at best (rule P).

WHERE THIS CODE COMES FROM. It was written for PatentFlow
(`src/patentflow/pipeline/verification.py`) and moved here in build step 08. Everything from
`_WS` down to the end of `check_support` was cut out of that file by line number, not retyped.
The only edits are two names: `passage.text` became `passage_text` and `fact.quote` became
`quote`, because this function takes plain strings and knows nothing about patents.
`patentflow.pipeline.verification` now imports every name from here, so there is ONE copy of
the rules. Proof that no verdict moved: `docs/prooflayer/VERIFY.md`.

WHAT IS GENERIC AND WHAT IS NOT. The checks work on any text. The word lists do not pretend to
be universal: `UNITS`, `ELEMENTS` and the formula pattern come from chemistry, and `LABEL_WORDS`
holds a few patent words ("publication", "patent"). On a text with no units and no formulas
those checks simply find nothing to compare. An application adds its own words that label a
statement without being content through `extra_label_words`.

HOW TO CHANGE A RULE. Any change to a list, a pattern or a threshold in this file changes
verdicts. It needs a `VERIFIER_VERSION` bump and old against new from
`benchmarks/evalbench/compare_verifier.py` (CONTRACT rule 3). The numbers measured for version 4
are in `docs/evalbench/CHECKER-V4.md`, those for version 5 in `docs/evalbench/CHECKER-V5.md`,
those for version 7 in `docs/evalbench/CHECKER-V7.md`.

A warning about the constants: code elsewhere may import `CONTEXT_CHARS` or `FRAMING_WORDS`
from here, but the functions below read THIS module's own names. Setting
`patentflow.pipeline.verification.CONTEXT_CHARS = 300` changes nothing. To try a rule with a
different constant, run a copy of this file as its own module, the way `compare_verifier.py`
does (`docs/prooflayer/DEBUGGING-NOTES.md`, note 2).
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections.abc import Iterator
from typing import NamedTuple

from prooflayer.models import CheckResult, SupportStatus

_WS = re.compile(r"\s+")
_NUM = re.compile(r"(?<![\w.])[-]?\d+(?:\.\d+)?")
UNITS = {
    "°c": re.compile(r"°\s*c\b"),
    "k": re.compile(r"\d\s*k\b"),
    "mah/g": re.compile(r"mah\s*/\s*g"),
    "wt%": re.compile(r"wt\s*%"),
    "mol/l": re.compile(r"mol\s*/\s*l\b"),
    "nm": re.compile(r"\bnm\b"),
    "μm": re.compile(r"[μµ]m\b"),
    "h": re.compile(r"\d\s*h\b"),
    "min": re.compile(r"\bmin\b"),
    "m2/g": re.compile(r"m\s*2\s*/\s*g|m²/g"),
    "%": re.compile(r"(?<!wt)\s*%"),
}
LABEL_WORDS = {
    "temperature",
    "duration",
    "atmosphere",
    "capacity",
    "concentration",
    "dimension",
    "material",
    "chemical",
    "formula",
    "composition",
    "condition",
    "process",
    "performance",
    "structure",
    "discloses",
    "disclosed",
    "disclosure",
    "describes",
    "described",
    "states",
    "stated",
    "publication",
    "patent",
    "document",
    "example",
    "the",
    "a",
    "an",
    "of",
    "in",
    "at",
    "for",
    "to",
    "and",
    "or",
    "with",
    "by",
    "is",
    "are",
    "be",
    "was",
    "were",
    "may",
    "can",
    "which",
    "that",
    "this",
    "from",
    "under",
    "as",
    "on",
    "its",
    "between",
    "about",
    "approximately",
}


# Version 4: words that only frame a statement ("The alloy CONTAINS Mg in the RANGE of ...").
# A quote written in symbols ("0.8% <=Mg<=1.5%") carries the element and the numbers and none
# of these words, so they are left out when the statement's content words are counted.
# The list is: the forms of contain, comprise, include and have, and "range(s)". Nothing else.
# Kept OFF the list on purpose, because each one is content:
# - weight, mass, mole, atomic, volume: the basis of a percentage;
# - preferably: it changes how strong a claim is;
# - every material, property and unit word.
FRAMING_WORDS = frozenset(
    {
        "contain",
        "contains",
        "contained",
        "containing",
        "comprise",
        "comprises",
        "comprised",
        "comprising",
        "include",
        "includes",
        "included",
        "including",
        "have",
        "has",
        "had",
        "having",
        "range",
        "ranges",
    }
)


_QUOTE_MARKS = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"'})


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    t = t.replace("−", "-").replace("–", "-").replace("—", "-").replace("µ", "μ")
    # Version 3: quotation-mark style is typography, not content. Documents use curly marks,
    # a model copying a quote usually writes straight ones.
    t = t.translate(_QUOTE_MARKS)
    t = _WS.sub(" ", t).strip().lower()
    return t


def numbers(text: str) -> list[str]:
    t = normalize(text)
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)  # 1,000 -> 1000
    out = []
    for n in _NUM.findall(t):
        n = n.lstrip("+")
        if "." in n:
            n = n.rstrip("0").rstrip(".")
        out.append(n)  # keep a leading minus: "-45 °C" must not verify against "45 °C"
    return out


def units(text: str) -> set[str]:
    t = normalize(text)
    return {u for u, pat in UNITS.items() if pat.search(t)}


_FORMULA = re.compile(r"\b(?:[A-Z][a-z]?[\d.]*(?:[+\-][xyδ])?){2,}\b")


ELEMENTS = {
    "H",
    "He",
    "Li",
    "Be",
    "B",
    "C",
    "N",
    "O",
    "F",
    "Ne",
    "Na",
    "Mg",
    "Al",
    "Si",
    "P",
    "S",
    "Cl",
    "Ar",
    "K",
    "Ca",
    "Sc",
    "Ti",
    "V",
    "Cr",
    "Mn",
    "Fe",
    "Co",
    "Ni",
    "Cu",
    "Zn",
    "Ga",
    "Ge",
    "As",
    "Se",
    "Br",
    "Kr",
    "Rb",
    "Sr",
    "Y",
    "Zr",
    "Nb",
    "Mo",
    "Tc",
    "Ru",
    "Rh",
    "Pd",
    "Ag",
    "Cd",
    "In",
    "Sn",
    "Sb",
    "Te",
    "I",
    "Xe",
    "Cs",
    "Ba",
    "La",
    "Ce",
    "Pr",
    "Nd",
    "Pm",
    "Sm",
    "Eu",
    "Gd",
    "Tb",
    "Dy",
    "Ho",
    "Er",
    "Tm",
    "Yb",
    "Lu",
    "Hf",
    "Ta",
    "W",
    "Re",
    "Os",
    "Ir",
    "Pt",
    "Au",
    "Hg",
    "Tl",
    "Pb",
    "Bi",
    "Po",
    "At",
    "Rn",
    "Fr",
    "Ra",
    "Ac",
    "Th",
    "Pa",
    "U",
    "Np",
    "Pu",
}
_PUBNO = re.compile(r"^(?:US|WO|EP|JP|CN|KR|DE|GB|FR|CA|AU)\d{4,}")


def formulas(text: str) -> list[str]:
    """Chemical formula tokens that carry digits (Na2Ti3O7, Na3+xTi3O7, SiO2).

    Every capitalised symbol must be a real element, and publication numbers are skipped,
    so "US20180040887A1" is not mistaken for a formula.
    """
    t = unicodedata.normalize("NFKC", text)
    out = []
    for m in _FORMULA.finditer(t):
        tok = m.group(0)
        if not any(c.isdigit() for c in tok) or _PUBNO.match(tok):
            continue
        symbols = re.findall(r"[A-Z][a-z]?", tok)
        if len(symbols) >= 2 and all(sym in ELEMENTS for sym in symbols):
            out.append(tok)
    return out


# Version of the acceptance rule, recorded with benchmark results.
# 1: at least 80% of the statement's content words must be in the quote.
# 2: as 1, or the missing words are in the sentence around the quote (see `quote_context`).
# 3: curly and straight quotation marks are the same character (see `normalize`).
# 4: (B) a listed abbreviation no longer ends the sentence around the quote, and that sentence
#    is followed for CONTEXT_CHARS = 600 characters instead of 300; (A) framing words
#    are not counted as content (see `FRAMING_WORDS`); (C) a negation the statement copied from
#    the same sentence, outside the quote, gives `partial` instead of `unsupported`; (D) a
#    formula that is in the sentence around the quote passes, with a warning.
#    Measured old against new in docs/evalbench/CHECKER-V4.md.
# 5: (E) a name exchanged for another name in the same place gives `unsupported`; (F) so does a
#    different word right after the same number, which is how a changed unit looks when the
#    unit is not in `UNITS` (see `exchanged_words`). Nothing else changed.
#    Measured old against new in docs/evalbench/CHECKER-V5.md.
# 6: (G) brackets ignored when matching the quote; (H) a claim element may take its words from
#    the claim's preamble; (I) a formula the sentence names as its subject; (J) hedge phrases are
#    not negations; (K) verb forms; (L) prosecution label words. benchmarks/VERIFIER-V6.md.
# 7: (T) a last punctuation mark the model added is ignored; (S) a quote may be up to three
#    verbatim pieces of the passage, in order, when the text left out limits nothing (owner
#    ruling 2026-11-28, datasets/patent-gate-v1/GUIDE.md 1.1). See `splice_pieces`. (P) earlier
#    work named in the passage before the quote and not in the statement gives `partial`.
#    Measured old against new in docs/evalbench/CHECKER-V7.md.
# 8: (A) the statement is the whole quote with more words in front of it ("the TiCl4 was" +
#    quote): `partial` at best, because the added words name a subject the quote does not
#    contain. Words that are only an article do not count. Gate 1 found the shape in all 6 of
#    the owner's wrong releases and in none of the 106 correct ones; docs/evalbench/GATE-V2.md
#    scores it on new runs. See `words_added_before_quote` and docs/evalbench/CHECKER-V8.md.
VERIFIER_VERSION = 8
CONTEXT_CHARS = 600
_SENTENCE_END = re.compile(r"[.!?]\s+")
# Abbreviations that end in a full stop without ending a sentence. The text is already lower
# case here, which is why three of them are narrower than the bare letters:
# - "al." counts only as "et al.": "the remainder being Al. The sheet ..." is a sentence end;
# - "ca." and "no." count only before a digit ("ca. 50 nm", "No. 4"): "Mg or Ca. The ..." and
#   "... or no. The ..." are sentence ends.
# "c." and "f." are NOT here: "at 400 °C. The sheet ..." really ends a sentence.
_ABBREVIATION = re.compile(r"(?<![a-z0-9])(wt|vol|e\.g|i\.e|figs?|approx|vs|et al|ca|no)$")
_ONLY_BEFORE_A_DIGIT = frozenset({"ca", "no"})
_NEGATION = re.compile(r"\b(not|no|without|free of)\b")
# Version 6, rule J. Fixed phrases that contain "not" or "without" but deny nothing: "include,
# but are not limited to, A and B" says A and B are included; "cancelled without prejudice"
# says they are cancelled. They are taken out before the negation test, on every side.
_HEDGE = re.compile(
    r"\b(?:but )?(?:are |is |being )?not (?:necessarily )?limited to\b"
    r"|\bwithout (?:being )?limit(?:ed|ation|ing)\b(?: to)?"
    r"|\bwithout prejudice\b"
)


def _negations(text_norm: str) -> list[str]:
    """The negation words of a normalised text, leaving out the phrases of `_HEDGE`."""
    return _NEGATION.findall(_HEDGE.sub(" ", text_norm))


# Version 6, rule H. The start of a claim or a list: "A method of X, comprising: a; b; and c."
_PREAMBLE_END = re.compile(r"\b(?:comprising|comprises|consisting of|consists of)\b")
# Version 6, rule G. Brackets the model leaves out when it copies a sentence.
_BRACKETS = re.compile(r"[()\[\]]")
_SYMBOL = re.compile(r"(?<![A-Za-z])([A-Z][a-z])(?![a-z])")
# Two-letter element symbols that are also ordinary capitalised English words.
_SYMBOL_WORDS = {"In", "As", "At", "Be", "He", "No", "Am"}


def _sentence_ends(text: str, start: int, stop: int) -> Iterator[re.Match[str]]:
    """Every real sentence end between `start` and `stop`: ". " but not after an abbreviation."""
    for m in _SENTENCE_END.finditer(text, start, stop):
        if text[m.start()] == ".":
            # The few characters before the full stop: do they end in a listed abbreviation?
            word = _ABBREVIATION.search(text[max(0, m.start() - 8) : m.start()])
            if word and (
                word.group(1) not in _ONLY_BEFORE_A_DIGIT or text[m.end() : m.end() + 1].isdigit()
            ):
                continue
        yield m


def quote_context(passage_norm: str, quote_norm: str) -> str:
    """The sentence of the passage that holds the quote, at most CONTEXT_CHARS either side.

    Both arguments are already normalised. Sentences are cut at ". ", except after the short
    list of abbreviations in `_ABBREVIATION`. An abbreviation that is not on the list
    ("Technol. ") still cuts the sentence, which makes the context shorter. That is safe
    against a wrong pass and can cause a wrong rejection.
    """
    i = passage_norm.find(quote_norm)
    if i < 0 or not quote_norm:
        return ""
    j = i + len(quote_norm)
    start = 0
    for m in _sentence_ends(passage_norm, 0, i):
        start = m.end()
    m = next(_sentence_ends(passage_norm, max(j - 1, 0), len(passage_norm)), None)
    end = m.start() + 1 if m else len(passage_norm)
    return passage_norm[max(start, i - CONTEXT_CHARS) : min(end, j + CONTEXT_CHARS)]


def element_symbols(text: str) -> set[str]:
    """Two-letter element symbols written in the text (Si, Fe, Cu), also inside formulas."""
    t = unicodedata.normalize("NFKC", text)
    return {m for m in _SYMBOL.findall(t) if m in ELEMENTS and m not in _SYMBOL_WORDS}


def content_terms(text: str, extra_label_words: frozenset[str] = frozenset()) -> list[str]:
    toks = re.findall(r"[a-zα-ω][a-zα-ω0-9/+\-]{2,}", normalize(text))
    return [t for t in toks if t not in LABEL_WORDS and t not in extra_label_words]


def _term_in(term: str, haystack: str) -> bool:
    if term in haystack:
        return True
    stem = term[:6] if len(term) > 6 else term
    if len(stem) >= 4 and stem in haystack:
        return True
    # Version 6, rule K: "adding" and "added" are one word. Compared by their base.
    base = _verb_base(term)
    return base is not None and any(
        _verb_base(w) == base for w in re.findall(r"[a-zα-ω][a-zα-ω0-9]*", haystack)
    )


def _verb_base(word: str) -> str | None:
    """The word without "-ing" or "-ed" (or a final "e"): adding, added, add -> "add".

    A doubled last letter is undone ("stopping" -> "stop") unless that leaves fewer than three
    letters ("add" stays "add"). Bases shorter than three letters are not used: "red", "bed"
    and "ring" are not verbs with an ending, and comparing "r" with "b" would mean nothing.
    """
    base = word
    for ending in ("ing", "ed"):
        if word.endswith(ending):
            base = word[: -len(ending)]
            if len(base) >= 4 and base[-1] == base[-2]:
                base = base[:-1]
            break
    else:
        if word.endswith("e"):
            base = word[:-1]
    return base if len(base) >= 3 else None


# ---------------------------------------------------------------------------------------
# Version 5: one word exchanged for another.
#
# THE GAP THIS CLOSES. `terms_supported` passes when 8 in 10 of the statement's content words
# are in the quote. That is right for a statement that sums a quote up in its own words. It is
# blind to a statement that copies a long sentence and changes ONE word: "computed with DFT"
# becomes "computed with GGA", and 13 of 14 words are still in the quote. `units_supported`
# has the same gap for every unit outside its list of eleven: it cannot miss "kPa" in the
# quote when it does not know that "MPa" in the statement is a unit.
#
# THE IDEA. Line the two texts up word by word, the way a diff tool lines up two versions of a
# file (`difflib.SequenceMatcher`). The result is a list of steps: these words are equal, these
# were added, these were dropped, these were replaced. Added and dropped words are what the
# older rules already weigh. What is new here is the step "exactly one word replaced by
# exactly one word, with the words around it unchanged". In that place the statement says
# something else than the quote does, and two kinds of such a word are treated as a change of
# content, not of wording:
#
#   (E) a NAME for another name   "DFT" -> "GGA", "BaZrS3" -> "SrZrS3", "GPT-4" -> "T5"
#   (F) the word right AFTER THE SAME NUMBER   "12 kPa" -> "12 MPa", "30 minutes" ->
#       "30 seconds", "95%" -> "95 ppm". That word says what the number counts. No list of
#       units is needed: the position after a number is what makes it a unit.
#
# WHY "exchanged in the same place" and not simply "every name of the statement must be in the
# quote". A statement often names its subject where the quote does not ("The NMC cathode kept
# 180 mAh/g" for a quote that starts at "kept"). That name is ADDED, it replaces nothing, and
# the rule for the sentence around the quote (version 2) decides about it. Only the line-up
# can tell an added name from an exchanged one.
#
# WHAT IT DOES NOT DO. An ordinary word exchanged for another ("silicon" -> "germanium",
# "increases" -> "decreases") is not looked at: by rules alone it cannot be told from a
# synonym. Two words exchanged in a row are not looked at either. Both are written down as
# limits in docs/evalbench/CHECKER-V5.md.

# A word, for the line-up. Three shapes, tried in this order:
#   1. it starts with a letter and may go on with letters, digits and inner "-", "+" or "/":
#      DFT, BaZrS3, GPT-4, mAh/g, GGA+U, state-of-the-art
#   2. a number: 12, 0.5, 1,000
#   3. a degree sign with its letter ("°C", also printed "° C"), or a lone "°" or "%"
# Everything else (commas, brackets, full stops) is left out. "95%" gives two words, "95" and
# "%", and so does "95 ppm": glued or spaced, the unit is its own word after its number.
_WORD = re.compile(r"[^\W\d_]\w*(?:[-+/]\w+)*|\d+(?:[.,]\d+)*|°\s?[CFK]\b|[°%]")


class Exchange(NamedTuple):
    """One word of the quote and the one word the statement has in its place."""

    quote_word: str
    statement_word: str
    number_before: str  # the number both texts have right before the word, or "" if none


def _words(text: str) -> list[str]:
    """The words of a text in order, capitals kept (they are how a name is recognised)."""
    t = unicodedata.normalize("NFKC", text)
    t = t.replace("−", "-").replace("–", "-").replace("—", "-").replace("µ", "μ")
    return _WORD.findall(t)


def _key(word: str) -> str:
    """What two words are compared by: no capitals, no hyphen, no space.

    "PVdF" and "PVDF" are one name, and so are "GPT-4" and "GPT4", "° C" and "°C".
    """
    return re.sub(r"[\s\-_]", "", word).casefold()


def _same_word(a: str, b: str) -> bool:
    """Two keys that are one word in two spellings: "min" and "minutes", "CNT" and "CNTs".

    The test: one begins with the other, and the shorter one has at least two characters.
    One character is too little to go on: "m" begins "mm", "min" and "mol", and those are
    four different units.
    """
    short, long = sorted((a, b), key=len)
    return a == b or (len(short) >= 2 and long.startswith(short))


def _is_name(word: str) -> bool:
    """Is this word written like a name: a capital after its first letter, or a digit in it?

    DFT, BaZrS3, GaN, pH, mAh/g, T5, Na2Ti3O7 are. "The", "Silicon" and "film" are not: a
    capital at the front only says where a sentence starts. This is a test a rule can apply,
    not a definition of what a name is. A name written like an ordinary word (Raman, Smith)
    is not seen by it.
    """
    if not word[:1].isalpha():
        return False
    return any(ch.isupper() for ch in word[1:]) or any(ch.isdigit() for ch in word)


def exchanged_words(statement: str, quote: str) -> list[Exchange]:
    """Every place where the statement has ONE different word for ONE word of the quote.

    Only two kinds are returned, because only these two are a change of content by rule:
    a name for a name (`number_before` is ""), and any word for another right after the same
    number (`number_before` holds that number).
    """
    q_words, s_words = _words(quote), _words(statement)
    q_keys, s_keys = [_key(w) for w in q_words], [_key(w) for w in s_words]
    # autojunk=False: by default the matcher ignores words that occur very often in a long
    # text, to be fast. Here every word counts and the texts are short.
    steps = difflib.SequenceMatcher(None, q_keys, s_keys, autojunk=False).get_opcodes()
    out: list[Exchange] = []
    for tag, q1, q2, s1, s2 in steps:
        # A step is (what happened, from where to where in the quote, from where to where in
        # the statement). Wanted: "replace", and one word on each side.
        if tag != "replace" or q2 - q1 != 1 or s2 - s1 != 1:
            continue
        old, new = q_words[q1], s_words[s1]
        if _same_word(q_keys[q1], s_keys[s1]):
            continue  # two spellings of one word
        if old[:1].isdigit() or new[:1].isdigit():
            continue  # a changed number is the business of `numbers_supported`
        before = q_words[q1 - 1] if q1 > 0 else ""
        after_same_number = before[:1].isdigit() and s1 > 0 and s_keys[s1 - 1] == q_keys[q1 - 1]
        # "from 5 to 10" against "between 5 and 10": the small words after a number are not
        # units. LABEL_WORDS holds them (to, and, or, of, in, at, ...).
        small = old.lower() in LABEL_WORDS or new.lower() in LABEL_WORDS
        if after_same_number and not small:
            out.append(Exchange(old, new, before))
        elif _is_name(old) and _is_name(new):
            out.append(Exchange(old, new, ""))
    return out


class RuleResult(NamedTuple):
    """What the rules say about ONE quote offered for ONE statement.

    `quote_found` is True when the quote is in the text. Only then can the caller place the
    quote on the page, and only then can the status be `supported` or `partial`.

    WHY a NamedTuple and not a dataclass: `compare_verifier.py` runs a copy of this file as a
    module that is not registered in `sys.modules`, and `@dataclass` looks its class's module
    up there and crashes when it is missing (`docs/prooflayer/DEBUGGING-NOTES.md`, note 3).
    A NamedTuple needs no such lookup, and it cannot be changed after it is built.
    """

    status: SupportStatus
    checks: list[CheckResult]
    warnings: list[str]
    quote_found: bool


def _element_with_preamble(p_norm: str, q_norm: str, context: str, missing: list[str]) -> bool:
    """Rule H (version 6): the quote is one whole element of a claim or list, and every word the
    statement adds is in the preamble of that sentence ("A method of X, comprising:").

    "A method of making a tile, comprising: mixing ...; pressing the mixture into a mould; and
    firing ..." supports "A method of making a tile comprises pressing the mixture into a
    mould": the claim says exactly that. Whole element means the quote starts right after ":"
    or ";" and ends right before ";" or "." or the end of the passage, so a piece cut out of
    an element does not count. Words from ANOTHER element do not count either: only the text
    up to and including "comprising" is the preamble.
    """
    i = p_norm.find(q_norm)
    if i < 0 or not missing:
        return False
    before = p_norm[:i].rstrip()
    after = p_norm[i + len(q_norm) :].lstrip()
    if not before.endswith((":", ";")) or not (after == "" or after.startswith((";", "."))):
        return False
    m = _PREAMBLE_END.search(context)
    if m is None or context.find(q_norm) < m.end():
        return False
    preamble = context[: m.end()]
    return all(_term_in(t, preamble) for t in missing)


def _symbols_named_in_sentence(statement: str, quote: str, context: str) -> set[str]:
    """Rule I (version 6): element symbols of a formula the sentence names as its subject.

    "The particles of MnO are aggregated ..." for the quote "and are aggregated ...": "Mn" is
    not in the quote, but "MnO", the formula it is part of, is written in the sentence BEFORE
    the quote, where a subject stands. Such a symbol is not a stray one. Three limits keep the
    meaning: the quote names no element of its own (otherwise the value may belong to that
    element: "0.1% <= Si <= 0.5%" says nothing about Fe); the word must be a formula, not a
    bare symbol ("Fe" alone is never excused); a formula the sentence does not write ("CuO"
    for a sentence about ZnO) is still stray.
    """
    if not context or element_symbols(quote):
        return set()
    start = context.find(normalize(quote))
    if start < 0:
        return set()
    words_before = set(re.findall(r"[a-z0-9]+", context[:start]))
    out: set[str] = set()
    for word in re.findall(r"[A-Za-z0-9]+", unicodedata.normalize("NFKC", statement)):
        symbols = element_symbols(word)
        if symbols and len(word) > 2 and word.lower() in words_before:
            out |= symbols
    return out


# Version 7, rules T and S.
_END_MARKS = ".;,:"
_SPLICE_TOKEN = re.compile(r"\d+(?:[.,]\d+)*|\w+|[^\w\s]")
_NUMBER_TOKEN = re.compile(r"\d+(?:[.,]\d+)*")
SPLICE_MAX_PIECES = 3
SPLICE_MIN_TOKENS = 3
# Text that may not be in the part a splice leaves out: it would limit what the pieces say
# (a negation, an exception, a restriction to an example or to the prior art, a comparison sign).
_SPLICE_LIMIT = re.compile(
    r"\b(?:not|no|without|free of|except|unless|only|never|examples?|comparative|conventional"
    r"|prior art|related art|background)\b|[<>≤≥≦≧]"
)
# A closed group ("selected from the group consisting of: (a) ...; (b) ...") may not be cut to some
# of its members: the joined quote would say the group is only those members.
_SPLICE_GROUP = re.compile(r"(?:consisting of|selected from|chosen from|one of)\s*:?\s*\(?\s*$")

# Rule P. Words that name earlier work.
_EARLIER_WORK = re.compile(
    r"\b(?:(?:kr|us|jp|cn|ep|wo|de|gb|fr)[ -]?\d{4,}|prior art|related art|conventional(?:ly)?"
    r"|background|known in the art|ha(?:s|ve) been proposed"
    r"|non-patent literature|patent literature|comparative example)\b"
)

# Rule P. A statement that names its source in other words ("In [47] ... is proposed",
# "according to", "earlier") does not present the quote as the document's own teaching.
_ATTRIBUTED = re.compile(
    r"\[\d+(?:\s*[,–-]\s*\d+)*\]|\b(?:proposed|reported|according to|earlier)\b"
)


_ARTICLES = frozenset({"the", "a", "an"})
_WORD_CHARS = re.compile(r"\w+")


def words_added_before_quote(statement: str, quote_norm: str) -> list[str]:
    """Rule A (version 8): the words the statement puts in front of the whole quote.

    Empty when the statement does not end with the whole quote, or when what stands in front of
    it is only an article. Both sides are compared normalised and without their last `.`, `;`,
    `,` or `:`, so a full stop on one side only does not matter.
    """
    s = normalize(statement).strip().rstrip(" " + _END_MARKS).strip()
    q = quote_norm.strip().rstrip(" " + _END_MARKS).strip()
    if not q or len(s) <= len(q) or not s.endswith(q):
        return []
    words = _WORD_CHARS.findall(s[: -len(q)])
    return [] if all(w in _ARTICLES for w in words) else words


def splice_pieces(quote_norm: str, passage_norm: str) -> list[tuple[int, int]] | None:
    """Rule S: the quote as 2 to 3 verbatim pieces of the passage, or None.

    Both texts are already normalised. Matching is on whole tokens (a number is one token), so
    "1000" can never be built from "1" and "000". A splice is accepted when:
    - every piece is at least SPLICE_MIN_TOKENS tokens and the pieces are in the passage's order;
    - there are at most SPLICE_MAX_PIECES pieces;
    - no number stands at the inner edge of a piece, where its bound or its unit would come from
      another place of the passage;
    - the text left out between two pieces holds nothing of `_SPLICE_LIMIT`;
    - no piece ends on the opener of a closed group (`_SPLICE_GROUP`).
    Returns the character span (start, end) of each piece in the passage. The fewest pieces win.
    """
    qt = [m.group() for m in _SPLICE_TOKEN.finditer(quote_norm)]
    pm = list(_SPLICE_TOKEN.finditer(passage_norm))
    pw = [m.group() for m in pm]
    if len(qt) < 2 * SPLICE_MIN_TOKENS:
        return None
    where: dict[str, list[int]] = {}
    for j, w in enumerate(pw):
        where.setdefault(w, []).append(j)

    def run(i: int, j: int) -> int:
        n = 0
        while i + n < len(qt) and j + n < len(pw) and qt[i + n] == pw[j + n]:
            n += 1
        return n

    def ok_piece(i: int, k: int, take: int) -> bool:
        first, last = qt[i], qt[i + take - 1]
        if i > 0 and _NUMBER_TOKEN.fullmatch(first):
            return False
        return not (i + take < len(qt) and _NUMBER_TOKEN.fullmatch(last))

    def search(i: int, j: int, left: int) -> list[tuple[int, int]] | None:
        if i == len(qt):
            return []
        if left == 0:
            return None
        best = None
        for k in where.get(qt[i], ()):
            if k < j:
                continue
            longest = run(i, k)
            for take in range(longest, SPLICE_MIN_TOKENS - 1, -1):
                if not ok_piece(i, k, take):
                    continue
                if i > 0 and _SPLICE_LIMIT.search(passage_norm[pm[j - 1].end() : pm[k].start()]):
                    continue
                if i > 0 and _SPLICE_GROUP.search(
                    passage_norm[max(0, pm[j - 1].end() - 40) : pm[j - 1].end()]
                ):
                    continue
                rest = search(i + take, k + take, left - 1)
                if rest is not None and (best is None or len(rest) + 1 < len(best)):
                    best = [(k, k + take)] + rest
        return best

    found = search(0, 0, SPLICE_MAX_PIECES)
    if not found or len(found) < 2:
        return None
    return [(pm[a].start(), pm[b - 1].end()) for a, b in found]


def check_support(
    statement: str,
    quote: str,
    passage_text: str,
    extra_label_words: frozenset[str] = frozenset(),
) -> RuleResult:
    """Run every rule on one statement, one quote and the text the quote is said to be in.

    The caller has already found the text (a passage, a chunk). "Is there such a passage at
    all" is the caller's check, because only the caller knows what an address looks like.
    The status is never `invalid_citation` and never `unverified` here.
    """
    checks: list[CheckResult] = []
    warnings: list[str] = []

    p_norm, q_norm = normalize(passage_text), normalize(quote)
    quote_ok = bool(q_norm) and q_norm in p_norm
    quote_detail = "exact match after whitespace/Unicode normalization"
    if not quote_ok:
        # Rule G (version 6). A copied sentence that differs from the source only by a bracket
        # ("... or rotary stencil)." copied as "... or rotary stencil.") says the same thing.
        # Only brackets are ignored: a full stop where the source goes on with ";" is still a
        # different quote, because it presents a part of a sentence as the whole of it.
        p_bare = _WS.sub(" ", _BRACKETS.sub("", p_norm))
        q_bare = _WS.sub(" ", _BRACKETS.sub("", q_norm)).strip()
        if len(q_bare) >= 20 and q_bare in p_bare:
            quote_ok, p_norm, q_norm = True, p_bare, q_bare
            quote_detail = "found when brackets are ignored"
            warnings.append("the quote differs from the passage by a bracket; read the passage")
    # Where the quote stands in the passage, for the sentence around it. A splice has no single
    # place; its span runs from the first piece to the last.
    span = q_norm
    if not quote_ok:
        # Rule T (version 7). A last full stop, semicolon, comma or colon the model put where the
        # source goes on. Version 6 refused it ("a full stop can join two items") while it already
        # accepted the same cut-off quote without the mark, so the mark was the only difference.
        q_cut = q_norm.rstrip(" " + _END_MARKS)
        if q_cut != q_norm and len(q_cut) >= 20 and q_cut in p_norm:
            quote_ok, q_norm, span = True, q_cut, q_cut
            quote_detail = "found when the quote's last punctuation mark is ignored"
    if not quote_ok:
        # Rule S (version 7, owner ruling 2026-11-28): pieces of this passage joined together.
        pieces = splice_pieces(q_norm.rstrip(" " + _END_MARKS), p_norm)
        if pieces is not None:
            quote_ok, span = True, p_norm[pieces[0][0] : pieces[-1][1]]
            quote_detail = f"found as {len(pieces)} pieces of the passage, in order"
            warnings.append(
                f"the quote joins {len(pieces)} pieces of the passage; the text left out between "
                "them was checked for limiting words only; read the passage"
            )
    checks.append(
        CheckResult(
            name="quote_in_passage",
            passed=quote_ok,
            detail=quote_detail if quote_ok else "quote text does not occur in the cited passage",
        )
    )

    # The sentence that holds the quote. Empty when the quote is not in the passage, so no rule
    # below can take anything from the passage for a quote that was not found.
    context = quote_context(p_norm, span) if quote_ok else ""

    stmt_nums, quote_nums = numbers(statement), numbers(quote)
    missing_nums = [n for n in stmt_nums if n not in quote_nums]
    checks.append(
        CheckResult(
            name="numbers_supported",
            passed=not missing_nums,
            detail="all numbers found in quote"
            if not missing_nums
            else f"not in quote: {', '.join(missing_nums)}",
        )
    )

    # Version 5: the places where the statement exchanges one word of the quote for another.
    exchanges = exchanged_words(statement, quote)
    swapped_units = [e for e in exchanges if e.number_before]
    swapped_names = [e for e in exchanges if not e.number_before]

    missing_units = sorted(units(statement) - units(quote))
    unit_problems = []
    if missing_units:
        unit_problems.append(f"not in quote: {', '.join(missing_units)}")
    # Rule F. The list above knows eleven units. This finds a changed unit by where it stands.
    unit_problems += [
        f"after the number {e.number_before} the quote has {e.quote_word!r}, "
        f"the statement has {e.statement_word!r}"
        for e in swapped_units
    ]
    checks.append(
        CheckResult(
            name="units_supported",
            passed=not unit_problems,
            detail="; ".join(unit_problems) if unit_problems else "all units found in quote",
        )
    )

    terms = [t for t in content_terms(statement, extra_label_words) if t not in FRAMING_WORDS]
    found = [t for t in terms if _term_in(t, q_norm)]
    quote_ratio = len(found) / len(terms) if terms else 1.0
    ratio = quote_ratio
    via_context = False
    detail = f"{len(found)}/{len(terms)} statement terms in quote"
    if quote_ratio < 0.8 and quote_ok:
        # A short quote ("0.1% <=Si<=0.5%") often leaves out words the statement needs
        # ("aluminium alloy contains"). Those words may come from the sentence around the
        # quote, but only if the quote still anchors the statement (its numbers, or at least
        # half its words) and names every element symbol the statement names.
        in_context = [t for t in terms if t not in found and _term_in(t, context)]
        anchored = (
            bool(stmt_nums)
            or quote_ratio >= 0.5
            or _element_with_preamble(p_norm, q_norm, context, [t for t in terms if t not in found])
        )
        stray_symbols = sorted(
            element_symbols(statement)
            - element_symbols(quote)
            - _symbols_named_in_sentence(statement, q_norm, context)
        )
        if in_context and anchored and not stray_symbols:
            ratio = (len(found) + len(in_context)) / len(terms)
            via_context = ratio >= 0.8
            found = found + in_context
            detail += f", {len(in_context)} more in the sentence around it"
        elif in_context and stray_symbols:
            detail += f"; element not in quote: {', '.join(stray_symbols)}"
    missing_terms = [t for t in terms if t not in found]
    checks.append(
        CheckResult(
            name="terms_supported",
            passed=ratio >= 0.8,
            detail=detail + (f"; missing: {', '.join(missing_terms[:6])}" if missing_terms else ""),
        )
    )
    if via_context:
        warnings.append(
            "some words of the statement come from the sentence around the quote, not from "
            "the quote itself; read the passage"
        )

    q_compact = q_norm.replace(" ", "")
    not_in_quote = [f for f in formulas(statement) if f.lower() not in q_compact]
    # Version 4 (owner ruling 2026-11-25): the passage may supply a formula that is the subject
    # of the sentence. The formula must be written in the sentence that holds the quote; a
    # formula that is in neither is a changed formula and stays `unsupported`.
    c_compact = context.replace(" ", "")
    from_sentence = [f for f in not_in_quote if f.lower() in c_compact]
    bad_formulas = [f for f in not_in_quote if f not in from_sentence]
    if bad_formulas:
        formula_detail = f"not in quote: {', '.join(bad_formulas)}"
    elif from_sentence:
        formula_detail = f"in the sentence around the quote: {', '.join(from_sentence)}"
    else:
        formula_detail = "all chemical formulas found in quote"
    checks.append(
        CheckResult(name="formulas_supported", passed=not bad_formulas, detail=formula_detail)
    )
    if from_sentence:
        warnings.append(
            "formula taken from the sentence around the quote, not from the quote itself; "
            "read the passage"
        )
    missing_nums += bad_formulas

    stmt_neg_words = set(_negations(normalize(statement)))
    stmt_neg = bool(stmt_neg_words)
    quote_neg = bool(_negations(q_norm))
    # Version 4: the statement has a negation and the quote has none. If every negation word of
    # the statement is written in the sentence that holds the quote, the statement copied more
    # of that sentence than the quote covers: `partial` at most. If one is not there, the
    # statement added it: `unsupported`, as before. This is a keyword test. It does not know
    # what the word negates, which is why the best verdict it allows is `partial`.
    neg_from_sentence = (
        stmt_neg and not quote_neg and bool(context) and stmt_neg_words <= set(_negations(context))
    )
    negation_added = stmt_neg and not quote_neg and not neg_from_sentence
    if stmt_neg != quote_neg:
        warnings.append("negation differs between statement and quote; check the meaning")
    if stmt_neg == quote_neg:
        negation_detail = "same polarity"
    elif neg_from_sentence:
        negation_detail = "the statement's negation is in the sentence around the quote, not in it"
    elif negation_added:
        negation_detail = "statement negates something the quote does not"
    else:
        negation_detail = "quote has a negation the statement drops"
    checks.append(
        CheckResult(
            name="negation_consistent", passed=stmt_neg == quote_neg, detail=negation_detail
        )
    )

    # Rule E (version 5). Last in the list so that the five older checks keep their places.
    checks.append(
        CheckResult(
            name="names_supported",
            passed=not swapped_names,
            detail="; ".join(
                f"the quote has {e.quote_word!r} where the statement has {e.statement_word!r}"
                for e in swapped_names
            )
            if swapped_names
            else "no name of the quote is exchanged for another",
        )
    )

    # Rule P (version 7). The passage names earlier work (a publication number, "conventional",
    # "prior art") BEFORE the quote, and the statement names none: the quote may describe that
    # earlier work, which the statement then presents as the document's own teaching (guide
    # reason `background_art`). A keyword test cannot tell, so the best verdict is `partial`.
    earlier = None
    if quote_ok:
        start = p_norm.find(span)
        earlier = _EARLIER_WORK.search(p_norm[: max(start, 0)])
        stmt_n = normalize(statement)
        if earlier and (_EARLIER_WORK.search(stmt_n) or _ATTRIBUTED.search(stmt_n)):
            earlier = None
    checks.append(
        CheckResult(
            name="earlier_work_named",
            passed=earlier is None,
            detail=f"the passage names earlier work before the quote ({earlier.group()!r}) and "
            "the statement does not"
            if earlier
            else "no earlier work named before the quote, or the statement names it",
        )
    )
    if earlier:
        warnings.append("the quote may describe earlier work; read the passage")

    # Rule A (version 8). Last in the list so that the older checks keep their places.
    added = words_added_before_quote(statement, q_norm) if quote_ok else []
    checks.append(
        CheckResult(
            name="no_words_added_before_quote",
            passed=not added,
            detail=f"the statement puts {' '.join(added)!r} in front of the whole quote"
            if added
            else "the statement does not put words in front of the whole quote",
        )
    )
    if added:
        warnings.append(
            "the statement adds words in front of the quote; check that the quote is about them"
        )

    # A changed unit or name is `unsupported`, like a changed number: the quote says something
    # about one thing and the statement says it about another.
    if (
        not quote_ok
        or missing_nums
        or unit_problems
        or swapped_names
        or ratio < 0.5
        or negation_added
    ):
        status = SupportStatus.unsupported
    elif ratio < 0.8 or stmt_neg != quote_neg or earlier or added:
        status = SupportStatus.partial
    else:
        status = SupportStatus.supported
    return RuleResult(status=status, checks=checks, warnings=warnings, quote_found=quote_ok)
