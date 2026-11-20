"""Stage 4: evidence verification.

Deterministic checks decide whether a fact may enter a report. An optional model judge can
only *downgrade* a fact (to `partial`, for human review); it can never upgrade one. This keeps
the guarantee simple: every reported fact has a quote that exists character-for-character in
the cited passage, and every number and unit in the statement appears in that quote.
"""

from __future__ import annotations

import re
import unicodedata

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


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    t = t.replace("−", "-").replace("–", "-").replace("—", "-").replace("µ", "μ")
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

    terms = content_terms(statement, extra_label_words)
    found = [t for t in terms if _term_in(t, q_norm)]
    ratio = len(found) / len(terms) if terms else 1.0
    missing_terms = [t for t in terms if t not in found]
    checks.append(
        CheckResult(
            name="terms_supported",
            passed=ratio >= 0.8,
            detail=f"{len(found)}/{len(terms)} statement terms in quote"
            + (f"; missing: {', '.join(missing_terms[:6])}" if missing_terms else ""),
        )
    )

    q_compact = q_norm.replace(" ", "")
    bad_formulas = [f for f in formulas(statement) if f.lower() not in q_compact]
    checks.append(
        CheckResult(
            name="formulas_supported",
            passed=not bad_formulas,
            detail="all chemical formulas found in quote"
            if not bad_formulas
            else f"not in quote: {', '.join(bad_formulas)}",
        )
    )
    missing_nums += bad_formulas

    stmt_neg = bool(re.search(r"\b(not|no|without|free of)\b", normalize(statement)))
    quote_neg = bool(re.search(r"\b(not|no|without|free of)\b", q_norm))
    negation_added = stmt_neg and not quote_neg
    if stmt_neg != quote_neg:
        warnings.append("negation differs between statement and quote; check the meaning")
    checks.append(
        CheckResult(
            name="negation_consistent",
            passed=stmt_neg == quote_neg,
            detail="same polarity"
            if stmt_neg == quote_neg
            else (
                "statement negates something the quote does not"
                if negation_added
                else "quote has a negation the statement drops"
            ),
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
