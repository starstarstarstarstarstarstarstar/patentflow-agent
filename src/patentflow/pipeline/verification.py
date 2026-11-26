"""Stage 4: evidence verification.

Deterministic checks decide whether a fact may enter a report. An optional model judge can
only *downgrade* a fact (to `partial`, for human review); it can never upgrade one. This keeps
the guarantee simple: every reported fact has a quote that exists character-for-character in
the cited passage, and every number and unit in the statement appears in that quote.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator

from patentflow.schemas import (
    CheckResult,
    Conflict,
    ExtractedFact,
    PatentDocument,
    SupportStatus,
    Verification,
)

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


# In a prosecution run the document type already says who is speaking, so these words label
# the speaker and need not appear in the quote ("The examiner rejected claims 1-5 ...").
PROSECUTION_LABEL_WORDS = frozenset(
    {"examiner", "applicant", "applicants", "office", "action", "uspto", "reply", "response"}
)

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
VERIFIER_VERSION = 4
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
    return len(stem) >= 4 and stem in haystack


def check_fact(
    fact: ExtractedFact,
    documents: dict[str, PatentDocument],
    statement: str | None = None,
    extra_label_words: frozenset[str] = frozenset(),
) -> Verification:
    statement = statement if statement is not None else fact.statement
    checks: list[CheckResult] = []
    warnings: list[str] = []

    doc = documents.get(fact.publication_number)
    passage = doc.passage(fact.passage_id) if doc else None
    if passage is None or passage.publication_number != fact.publication_number:
        checks.append(
            CheckResult(
                name="citation_exists",
                passed=False,
                detail=f"passage {fact.passage_id!r} is not in "
                f"{fact.publication_number} as retrieved in this run",
            )
        )
        return Verification(
            fact_id=fact.fact_id,
            status=SupportStatus.invalid_citation,
            checks=checks,
            warnings=warnings,
        )
    checks.append(CheckResult(name="citation_exists", passed=True, detail=fact.passage_id))

    p_norm, q_norm = normalize(passage.text), normalize(fact.quote)
    quote_ok = bool(q_norm) and q_norm in p_norm
    checks.append(
        CheckResult(
            name="quote_in_passage",
            passed=quote_ok,
            detail="exact match after whitespace/Unicode normalization"
            if quote_ok
            else "quote text does not occur in the cited passage",
        )
    )

    # The sentence that holds the quote. Empty when the quote is not in the passage, so no rule
    # below can take anything from the passage for a quote that was not found.
    context = quote_context(p_norm, q_norm) if quote_ok else ""

    stmt_nums, quote_nums = numbers(statement), numbers(fact.quote)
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

    missing_units = sorted(units(statement) - units(fact.quote))
    checks.append(
        CheckResult(
            name="units_supported",
            passed=not missing_units,
            detail="all units found in quote"
            if not missing_units
            else f"not in quote: {', '.join(missing_units)}",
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
        anchored = bool(stmt_nums) or quote_ratio >= 0.5
        stray_symbols = sorted(element_symbols(statement) - element_symbols(fact.quote))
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

    stmt_neg_words = set(_NEGATION.findall(normalize(statement)))
    stmt_neg = bool(stmt_neg_words)
    quote_neg = bool(_NEGATION.search(q_norm))
    # Version 4: the statement has a negation and the quote has none. If every negation word of
    # the statement is written in the sentence that holds the quote, the statement copied more
    # of that sentence than the quote covers: `partial` at most. If one is not there, the
    # statement added it: `unsupported`, as before. This is a keyword test. It does not know
    # what the word negates, which is why the best verdict it allows is `partial`.
    neg_from_sentence = (
        stmt_neg
        and not quote_neg
        and bool(context)
        and stmt_neg_words <= set(_NEGATION.findall(context))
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

    if passage.partial:
        warnings.append("source passage is an excerpt, not the full section")
    if doc.machine_translation:
        warnings.append("source text is a machine translation")
    if doc.is_fixture:
        warnings.append("source is an offline fixture, not a live retrieval")

    if not quote_ok or missing_nums or missing_units or ratio < 0.5 or negation_added:
        status = SupportStatus.unsupported
    elif ratio < 0.8 or stmt_neg != quote_neg:
        status = SupportStatus.partial
    else:
        status = SupportStatus.supported
    return Verification(fact_id=fact.fact_id, status=status, checks=checks, warnings=warnings)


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
