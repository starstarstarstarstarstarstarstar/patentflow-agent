"""Check a summary sentence against the quotes it cites.

A summary sentence is written by the model from several facts. It has no quote of its own, so the
quote-in-passage step of `check_support` cannot run on it. What can run are the statement-side
rules of `check_support`, with the cited quotes as the text: each number, unit, formula, element
symbol and name of the sentence must be in at least one cited quote, each number written with a unit
must be written with that unit in a cited quote, and the sentence may not add a
negation that no cited quote has. A sentence that fails is WITHHELD and shown as withheld, never
silently dropped.

This module uses the public helpers of `rules.py` and changes none of them: `rules.py` is locked for
gate 1 (docs/evalbench/GATE-V1.md section 4). Limits, stated where the code is: it cannot see a
paraphrase that changes meaning without changing a number, unit, symbol, name or negation; a
negation the sentence DROPS is not caught; no person has labelled any summary sentence, so it is
measured by constructed controls only (`benchmarks/sentence_check/controls.py`).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from prooflayer.verify.rules import (
    _is_name,
    _key,
    _negations,
    _same_word,
    _words,
    element_symbols,
    formulas,
    normalize,
    numbers,
    units,
)

SENTENCE_CHECK_VERSION = 1

# Spellings of one unit that are one unit. `rules.UNITS` (locked) does not know time words, so a
# sentence that says minutes where the quote says hours would pass the unit check; the quantity
# check below compares each number with the word written after it.
_SAME_UNIT = {
    **dict.fromkeys(("h", "hr", "hrs", "hour", "hours"), "h"),
    **dict.fromkeys(("min", "mins", "minute", "minutes"), "min"),
    **dict.fromkeys(("s", "sec", "secs", "second", "seconds"), "s"),
    **dict.fromkeys(("d", "day", "days"), "day"),
    **dict.fromkeys(("°c", "c"), "°c"),
}


def _unit_of(word: str) -> str | None:
    """The unit a word names, in one spelling, or None when it is not a unit."""
    k = _key(word)
    if k in _SAME_UNIT:
        return _SAME_UNIT[k]
    if units(word) or "%" in word or word.startswith("°"):
        return k
    return None


_DEGREES = re.compile(r"\bdeg(?:rees?)?\.?\s*(C|F|K)(?:elsius|ahrenheit|elvin)?\b", re.IGNORECASE)


def _quantities(text: str) -> tuple[set[tuple[str, str]], set[str], set[str]]:
    """Numbers and the unit written after each, in one text.

    Returns (number, unit) pairs ("2 h" -> ("2", "h")), the numbers written with no unit after them
    ("between 1 and 30 hours": "1"), and every unit the text names.
    """
    words = _words(_DEGREES.sub(lambda m: "°" + m.group(1).upper(), text))
    pairs, bare, named = set(), set(), set()
    for a, b in zip(words, [*words[1:], ""]):
        u = _unit_of(b) if b else None
        if u is not None:
            named.add(u)
        if not a[:1].isdigit() or not (n := numbers(a)):
            continue
        if u is None:
            bare.add(n[0])
        else:
            pairs.add((n[0], u))
    return pairs, bare, named


def _quantity_backed(n: str, u: str, quotes: list[str]) -> bool:
    """One quote writes `n` with `u`, or writes `n` bare and names `u` (a unit given once for a list)."""
    for q in quotes:
        pairs, bare, named = _quantities(q)
        if (n, u) in pairs or (n in bare and u in named):
            return True
    return False


@dataclass(frozen=True)
class SentenceCheck:
    passed: bool
    reasons: list[str] = field(default_factory=list)


def check_sentence(
    sentence: str,
    cited_quotes: list[str],
    *,
    allowed_names: Iterable[str] = (),
    number_ok: Callable[[str, str], bool] | None = None,
) -> SentenceCheck:
    """Is everything checkable in `sentence` backed by one of `cited_quotes`?

    `allowed_names` are words the caller vouches for (publication numbers of the cited facts).
    `number_ok(n, sentence)` lets the caller pass numbers that are not claims (a count of documents).
    """
    if not cited_quotes:
        return SentenceCheck(False, ["cites no quote"])
    out: list[str] = []
    joined = "\n".join(cited_quotes)

    q_nums = set(numbers(joined))
    stray = [
        n
        for n in numbers(sentence)
        if n not in q_nums and not (number_ok and number_ok(n, sentence))
    ]
    if stray:
        out.append(f"number not in the cited quotes: {', '.join(dict.fromkeys(stray))}")

    s_pairs = _quantities(sentence)[0]
    moved = [f"{n} {u}" for n, u in sorted(s_pairs) if not _quantity_backed(n, u, cited_quotes)]
    if moved:
        out.append(f"quantity not in the cited quotes: {', '.join(moved)}")

    q_units = {_SAME_UNIT.get(u, u) for u in units(joined)} | _quantities(joined)[2]
    extra_units = {u for u in units(sentence) if _SAME_UNIT.get(u, u) not in q_units}
    if extra_units:
        out.append(f"unit not in the cited quotes: {', '.join(sorted(extra_units))}")

    q_forms = {normalize(f) for f in formulas(joined)}
    extra_forms = [f for f in formulas(sentence) if normalize(f) not in q_forms]
    if extra_forms:
        out.append(f"formula not in the cited quotes: {', '.join(dict.fromkeys(extra_forms))}")

    extra_syms = element_symbols(sentence) - element_symbols(joined)
    if extra_syms:
        out.append(f"element symbol not in the cited quotes: {', '.join(sorted(extra_syms))}")

    allowed = {_key(a) for a in allowed_names}
    q_keys = {_key(w) for w in _words(joined)}
    skip = {normalize(f) for f in formulas(sentence)}  # already judged as formulas
    names = [
        w
        for w in _words(sentence)
        if _is_name(w)
        and normalize(w) not in skip
        and _key(w) not in allowed
        and not any(_same_word(_key(w), k) for k in q_keys)
    ]
    if names:
        out.append(f"name not in the cited quotes: {', '.join(dict.fromkeys(names))}")

    added = set(_negations(normalize(sentence))) - set(_negations(normalize(joined)))
    if added:
        out.append(f"negation not in the cited quotes: {', '.join(sorted(added))}")

    return SentenceCheck(not out, out)
