"""The support checker moved into the engine (build step 08). Nothing a caller sees may change.

Three promises are held here:

1. every name `patentflow.pipeline.verification` used to define is still importable from it,
   and it is the engine's object, not a second copy;
2. the live checker says exactly what it said before the move about all 200 benchmark items:
   the verdict, every check with its detail text, every warning;
3. `benchmarks/evalbench/compare_verifier.py` can still switch a rule off. This is the one
   thing the move could break without any verdict moving: see
   `docs/prooflayer/DEBUGGING-NOTES.md`, note 2.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

from evalbench.io import read_jsonl
from evalbench.schema import Origin, SupportItem
from patentflow.pipeline import verification
from prooflayer.verify import rules

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "benchmarks" / "evalbench"
REAL = ROOT / "datasets" / "patent-chem-v1"

# Everything the module defined at commit 62e1d23, the last one before the move. Typed out and
# not read from git, because CI checks out a copy without history.
RULE_NAMES = [
    "_ABBREVIATION",
    "_FORMULA",
    "_NEGATION",
    "_NUM",
    "_ONLY_BEFORE_A_DIGIT",
    "_PUBNO",
    "_QUOTE_MARKS",
    "_SENTENCE_END",
    "_SYMBOL",
    "_SYMBOL_WORDS",
    "_WS",
    "CONTEXT_CHARS",
    "ELEMENTS",
    "FRAMING_WORDS",
    "LABEL_WORDS",
    "UNITS",
    "VERIFIER_VERSION",
    "_sentence_ends",
    "_term_in",
    "content_terms",
    "element_symbols",
    "formulas",
    "normalize",
    "numbers",
    "quote_context",
    "units",
]
STAYED_IN_PATENTFLOW = [
    "PROSECUTION_LABEL_WORDS",
    "check_fact",
    "apply_judge",
    "find_conflicts",
    "_range",
]

# sha256 of the dump made by `_dump()` below, taken BEFORE the move from the checker as it was
# at commit 62e1d23 (version 4). A change detector, not a score: when a rule changes on purpose,
# this moves, and the new value goes in with the `VERIFIER_VERSION` bump.
DUMP_BEFORE_THE_MOVE = "273941c2b2653313ab338c45675563248e65b64dba93fe0d27f5d24db8d8763b"
# The same dump under version 5 (2026-11-26). The old value stays above: the frozen copy of
# version 4 must still give it, which is the proof that the copy is the checker that was moved.
DUMP_VERSION_5 = "6eac2b747dc83e85657562e9f6d0582f40c4459a367ecb17a814548a88df7d67"


def load_script(name: str):
    """A file of `benchmarks/evalbench/`, loaded from its path (the folder is not a package)."""
    sys.path.insert(0, str(SCRIPTS))  # the scripts import each other by bare name
    try:
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(SCRIPTS))
    return module


def test_every_old_name_is_still_importable_from_the_old_path():
    missing = [n for n in RULE_NAMES + STAYED_IN_PATENTFLOW if not hasattr(verification, n)]
    assert missing == []


def test_the_old_path_holds_the_engines_objects_not_copies():
    # `is`, not `==`: one object under two names. Two equal copies would drift apart the first
    # time somebody edits one of them.
    different = [n for n in RULE_NAMES if getattr(verification, n) is not getattr(rules, n)]
    assert different == []


def test_the_rule_code_is_no_longer_written_in_the_patentflow_module():
    source = (ROOT / "src" / "patentflow" / "pipeline" / "verification.py").read_text()
    assert "def normalize" not in source and "def quote_context" not in source
    assert "VERIFIER_VERSION = " not in source


def _rows(checker=verification) -> list[dict]:
    versions = load_script("checker_versions")
    rows = []
    for item in read_jsonl(REAL / "support_items.jsonl", SupportItem):
        v = versions.judge(checker, item)
        rows.append(
            {
                "id": item.item_id,
                "status": v.status.value,
                "checks": [[c.name, c.passed, c.detail] for c in v.checks],
                "warnings": v.warnings,
            }
        )
    return rows


def _dump(checker=verification) -> str:
    return json.dumps(_rows(checker), ensure_ascii=False, indent=0, sort_keys=True)


def test_the_frozen_version_4_gives_all_200_items_the_dump_taken_before_the_move():
    version_4 = load_script("checker_versions").frozen(4)
    assert hashlib.sha256(_dump(version_4).encode()).hexdigest() == DUMP_BEFORE_THE_MOVE


def test_all_200_items_get_the_verdict_checks_and_warnings_recorded_for_version_5():
    # Since version 6 the live checker is newer; the frozen copy of version 5 must still give
    # exactly the dump recorded when version 5 was live.
    version_5 = load_script("checker_versions").frozen(5)
    assert hashlib.sha256(_dump(version_5).encode()).hexdigest() == DUMP_VERSION_5


def test_version_6_moved_two_unlabelled_items_to_supported_and_nothing_else():
    # Version 5 beside version 6 (benchmarks/VERIFIER-V6.md), item by item. Two system outputs
    # nobody has labelled move from `partial` to `supported`: one through rule K ("exposed"
    # matched by its verb form), one through rule J ("not limited to" is not a negation).
    versions = load_script("checker_versions")
    old = {r["id"]: r for r in _rows(versions.frozen(5))}
    new = {r["id"]: r for r in _rows(versions.frozen(6))}
    moved = sorted((i, old[i]["status"], new[i]["status"]) for i in old if old[i] != new[i])
    assert moved == [
        ("sys-1ff6b691a2cb", "partial", "supported"),
        ("sys-569d367719b3", "partial", "supported"),
    ]


def test_version_7_moved_on_the_200_patent_items():
    # Version 6 beside version 7 (docs/evalbench/CHECKER-V7.md), item by item.
    versions = load_script("checker_versions")
    old = {r["id"]: r["status"] for r in _rows(versions.frozen(6))}
    new = {r["id"]: r["status"] for r in _rows(versions.frozen(7))}
    moved = sorted((i, old[i], new[i]) for i in old if old[i] != new[i])
    assert moved == MOVED_V7


# Version 7 beside version 8 (rule A, docs/evalbench/GATE-V2.md section 2). 22 system outputs
# move from `supported` to `partial`, each a statement that puts words in front of its whole
# quote. Six carry an expert label (guide 1.0): sys-01f158ebbcdc `partial` (a right hold),
# sys-23f685864c8f, sys-a7cbfdd36680, sys-b7bd0b2b4b63, sys-e69555e34c8a, sys-ef6d611d8581
# `supported` (five wrong holds). The other 16 nobody has labelled.
MOVED_V8 = [
    (i, "supported", "partial")
    for i in (
        "sys-01f158ebbcdc",
        "sys-23f685864c8f",
        "sys-28205f1e986f",
        "sys-50ea0a4a05f8",
        "sys-52c4ce842c12",
        "sys-63d47b4d8be5",
        "sys-6de56f03b78f",
        "sys-729329e6d3c1",
        "sys-7ea044f8fdec",
        "sys-97664d8ed163",
        "sys-98bb0a095290",
        "sys-9b5882d8cfce",
        "sys-a73132e6a02a",
        "sys-a7cbfdd36680",
        "sys-b010869a96c4",
        "sys-b7bd0b2b4b63",
        "sys-b8e90b255116",
        "sys-d15a765c25ba",
        "sys-e69555e34c8a",
        "sys-ec0548e6983e",
        "sys-ef6d611d8581",
        "sys-fa8326c20eb4",
    )
]
RULE_A = "no_words_added_before_quote"
RULE_A_WARNING = (
    "the statement adds words in front of the quote; check that the quote is about them"
)


def test_version_8_moves_on_the_200_patent_items_and_only_by_rule_a():
    old = {r["id"]: r for r in _rows(load_script("checker_versions").frozen(7))}
    new = {r["id"]: r for r in _rows()}
    moved = sorted(
        (i, old[i]["status"], new[i]["status"]) for i in old if old[i]["status"] != new[i]["status"]
    )
    assert moved == MOVED_V8
    for i in old:
        rule_a = [c for c in new[i]["checks"] if c[0] == RULE_A]
        # Take rule A's row and warning away and every item says what version 7 said.
        assert [c for c in new[i]["checks"] if c[0] != RULE_A] == old[i]["checks"], i
        assert [w for w in new[i]["warnings"] if w != RULE_A_WARNING] == old[i]["warnings"], i
        if (i, "supported", "partial") in MOVED_V8:
            assert rule_a and not rule_a[0][1], i
    # Rule A also fails on 9 items that were held back already (5 partial, 4 unsupported);
    # 3 items stop before the checks run and have no rule A row.
    fails = [i for i in new if any(c[0] == RULE_A and not c[1] for c in new[i]["checks"])]
    assert len(fails) == 22 + 9
    assert sum(1 for i in new if not any(c[0] == RULE_A for c in new[i]["checks"])) == 3


def test_version_5_moved_no_verdict_on_the_200_patent_items_and_this_is_all_it_changed():
    # A hash only says "something moved". This says what, item by item, version 4 beside 5.
    old = {r["id"]: r for r in _rows(load_script("checker_versions").frozen(4))}
    new = {r["id"]: r for r in _rows(load_script("checker_versions").frozen(5))}
    assert [i for i in old if old[i]["status"] != new[i]["status"]] == []
    assert [i for i in old if old[i]["warnings"] != new[i]["warnings"]] == []
    # The new check (rule E) is one more row at the end. It fails on one item, a planted
    # fault that was `unsupported` already because its formula is not in the quote.
    names = {i: [c for c in new[i]["checks"] if c[0] == "names_supported"] for i in new}
    assert sorted(i for i, rows in names.items() if rows and not rows[0][1]) == ["con-E028"]
    # Take that row away and the checks are the old ones, except the unit check of two
    # planted faults: rule F adds "after the number ..." to a detail that failed before.
    older_checks_differ = sorted(
        i
        for i in old
        if [c for c in new[i]["checks"] if c[0] != "names_supported"] != old[i]["checks"]
    )
    assert older_checks_differ == ["con-E025", "con-E030"]


# ---- the compare script must still be able to switch a rule off


def _item(statement: str, quote: str, passage: str) -> SupportItem:
    return SupportItem(
        item_id="made-up-1",
        doc_id="doc-1",
        passage_id="doc-1:p1",
        family_id="doc-1",
        statement=statement,
        quote=quote,
        passage_text=passage,
        origin=Origin(kind="system_output", source="test", produced_by="test"),
    )


def test_the_compare_script_reads_the_engine_file():
    compare = load_script("compare_verifier")
    assert "def check_support" in compare.new_source()


def test_switching_the_framing_words_off_moves_a_verdict():
    # Made-up text. "contains" and "range" only frame the statement, so version 4 does not
    # count them. With that rule switched off they count, are found nowhere, and the statement
    # falls from `supported` to `unsupported`.
    compare = load_script("compare_verifier")
    source = compare.new_source()
    item = _item(
        "The alloy contains Mg in the range of 0.8% to 1.5%.",
        "0.8% <=Mg<=1.5%",
        "The aluminium alloy sheet has 0.8% <=Mg<=1.5% by mass. It is rolled.",
    )
    assert compare.verdict(compare.live_checker(source), item) == "supported"
    off = compare.with_rules_off(source, ("A framing words",))
    assert compare.verdict(off, item) == "unsupported"


def test_a_smaller_context_window_moves_a_verdict():
    # "alloy" stands 400 characters before the quote, in the same sentence: inside a window of
    # 600 characters, outside one of 300.
    compare = load_script("compare_verifier")
    source = compare.new_source()
    item = _item(
        "The alloy has Mg at 0.8% to 1.5%.",
        "0.8% <=Mg<=1.5%",
        "The alloy, " + "very " * 80 + "carefully cast, has 0.8% <=Mg<=1.5% by mass.",
    )
    assert compare.verdict(compare.live_checker(source), item) == "supported"
    assert compare.verdict(compare.live_checker(source, CONTEXT_CHARS=300), item) == "unsupported"


def test_a_constant_set_on_the_old_path_changes_nothing(monkeypatch):
    # The trap written down in the module's docstring, shown: the engine's functions read the
    # engine's own names. If this test ever fails, the trap is gone and the docstring is wrong.
    passage = "The alloy, " + "very " * 80 + "carefully cast, has 0.8% <=Mg<=1.5% by mass."
    before = verification.quote_context(passage.lower(), "0.8% <=mg<=1.5%")
    monkeypatch.setattr(verification, "CONTEXT_CHARS", 10)
    assert verification.quote_context(passage.lower(), "0.8% <=mg<=1.5%") == before


# Ten quotes, each joined from 2 pieces of its passage (rule S), move to `supported`. Two carry an
# expert label made under guide 1.0, which counted any splice as `invalid_citation`:
# sys-3ad01ac67860 (a broader range left out) and sys-484dc4041dea (another way of curing left
# out). The owner's ruling of 2026-11-28 (guide 1.1) accepts both kinds. The two splices that cut a
# closed group to one member (sys-0ac5b1c26efc, sys-256602db1132, labelled `partial`) stay held.
MOVED_V7 = [
    (i, "unsupported", "supported")
    for i in (
        "sys-3667bdd6006c",
        "sys-3ad01ac67860",
        "sys-484dc4041dea",
        "sys-a31720779b29",
        "sys-a460970257f2",
        "sys-ca375026a047",
        "sys-cc3b2cc75c97",
        "sys-e9ea36b3eaf0",
        "sys-ee0568ff3549",
        "sys-f9bd42dd9628",
    )
]
