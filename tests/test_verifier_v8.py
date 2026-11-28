"""Version 8 of the support checker: rule A, words added in front of the whole quote.

The statement is the whole quote with more words in front of it ("the TiCl4 was" + quote). The
added words name a subject the quote does not contain, so the best verdict is `partial`. Words
that are only an article (the, a, an) do not count. Spec: docs/evalbench/GATE-V2.md section 2.
The made-up texts below are invented; no patent is quoted, except in the last test, which reads
the gate-1 items as they are stored.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from evalbench.io import read_jsonl
from evalbench.schema import SupportItem
from prooflayer.verify.rules import VERIFIER_VERSION, check_support

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))
import checker_versions  # noqa: E402

V7 = checker_versions.frozen(7)  # PatentFlow's check_fact around the frozen rule file
V7_RULES = checker_versions.module_from_source(
    "rules_v7_for_v8_test", checker_versions.frozen_source(7)
)

RULE_A = "no_words_added_before_quote"
WARNING = "the statement adds words in front of the quote; check that the quote is about them"
PASSAGE = (
    "In the first example the TiCl4 was supplied to a separate vaporizer heated to 150° C. "
    "It was then carried to the chamber by argon."
)
QUOTE = "supplied to a separate vaporizer heated to 150° C."


def verdict(statement, quote=QUOTE, passage=PASSAGE):
    return check_support(statement, quote, passage)


def rule_a(v):
    return next(c for c in v.checks if c.name == RULE_A)


def test_version_is_8():
    assert VERIFIER_VERSION == 8


def test_a_fires_on_the_shape_of_the_six_gate_1_errors():
    v = verdict("the TiCl4 was supplied to a separate vaporizer heated to 150° C.")
    assert v.status.value == "partial"
    assert not rule_a(v).passed
    assert "ticl4" in rule_a(v).detail
    assert WARNING in v.warnings
    # Version 7 released it.
    assert (
        V7_RULES.check_support(
            "the TiCl4 was supplied to a separate vaporizer heated to 150° C.", QUOTE, PASSAGE
        ).status.value
        == "supported"
    )


def test_a_does_not_fire_when_the_statement_is_the_quote():
    v = verdict(QUOTE)
    assert rule_a(v).passed
    assert WARNING not in v.warnings
    assert v.status.value == "supported"


def test_a_does_not_fire_when_the_only_word_in_front_is_an_article():
    quote = "TiCl4 was supplied to a separate vaporizer heated to 150° C."
    v = verdict("The TiCl4 was supplied to a separate vaporizer heated to 150° C.", quote)
    assert rule_a(v).passed
    assert v.status.value == "supported"


def test_a_does_not_fire_when_the_statement_goes_on_after_the_quote():
    quote = "the TiCl4 was supplied to a separate vaporizer"
    v = verdict("The TiCl4 was supplied to a separate vaporizer heated to 150° C.", quote)
    assert rule_a(v).passed
    assert WARNING not in v.warnings


def test_a_full_stop_on_one_side_only_does_not_matter():
    # Quote with a full stop, statement without, and the other way round: rule A sees the same
    # two texts both times, so it fires both times.
    no_stop = "supplied to a separate vaporizer heated to 150° C"
    with_stop = "the TiCl4 was supplied to a separate vaporizer heated to 150° C."
    without = "the TiCl4 was supplied to a separate vaporizer heated to 150° C"
    assert not rule_a(verdict(without, QUOTE)).passed
    assert not rule_a(verdict(with_stop, no_stop)).passed
    # And the statement that IS the quote, the stop on one side only, still passes the rule.
    assert rule_a(verdict(no_stop, QUOTE)).passed
    assert rule_a(verdict(QUOTE, no_stop)).passed


def test_on_the_150_gate_1_items_v8_releases_106_all_owner_supported():
    # DEVELOPMENT DATA, NOT A GATE RESULT. These 150 items were scored once by gate 1 (v7
    # failed, docs/evalbench/GATE-V1-RESULT.md) and rule A was found by looking at them
    # (benchmarks/second_opinion/README.md). This pins what rule A does on the items it was
    # made from; the gate for version 8 is docs/evalbench/GATE-V2.md, on new runs.
    rows = json.loads((ROOT / "benchmarks" / "second_opinion" / "gate1_dev.json").read_text())
    owner = {r["item_id"]: r["owner"] for r in rows["rows"]}
    items = list(
        read_jsonl(ROOT / "datasets" / "patent-gate-v1" / "support_items.jsonl", SupportItem)
    )
    assert len(items) == 150 and set(owner) == {i.item_id for i in items}
    from patentflow.pipeline import verification as live

    released_v8 = [
        i.item_id for i in items if checker_versions.judge(live, i).status.value == "supported"
    ]
    released_v7 = [
        i.item_id for i in items if checker_versions.judge(V7, i).status.value == "supported"
    ]
    assert len(released_v7) == 112
    assert len(released_v8) == 106
    assert set(released_v8) <= set(released_v7)
    assert all(owner[i] == "supported" for i in released_v8)
    # The six v7 releases rule A holds back are the six the owner called wrong.
    held = set(released_v7) - set(released_v8)
    assert len(held) == 6 and all(owner[i] != "supported" for i in held)
