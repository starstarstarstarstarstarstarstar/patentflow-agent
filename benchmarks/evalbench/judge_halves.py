"""The support judge on ONE half of the split: version 1 beside version 2.

    .venv/bin/python benchmarks/evalbench/judge_halves.py development
    .venv/bin/python benchmarks/evalbench/judge_halves.py development --v2 var/x.work.jsonl
    .venv/bin/python benchmarks/evalbench/judge_halves.py held-out      # ONCE, after the freeze

WHY THIS SCRIPT. `evalbench run` prints version 2 by its rule. This script prints what the
write-up needs beside it: version 1 on the same half (the "before"), the reading of each
development disagreement, and two side figures that are NOT the rule.

IT FILTERS FIRST. The half is chosen by item id from `sampling/judge_split_2.json` before any
item, label or judge record is kept. `development` never loads a held-out item. `held-out`
prints figures and item ids only, never a statement, a quote or a passage.

THE TWO SIDE FIGURES, fixed before the held-out run, never the headline, never the pass:

1. "Without the three labels known to be wrong". `docs/evalbench/LABEL-LOG.md` names three
   expert labels that accept a changed unit on an item built to carry that fault: con-E025,
   con-E027, con-E030. A judge that reads the unit is counted as wrong on them. This figure
   leaves those three items out (two are in the development half, one is held out). The list
   comes from the label log, written before version 2 existed; no item was added to it.
2. "A judge that follows the guide" (development half only). The expert's labels with five of
   them replaced by what the guide or the construction says (`GUIDE_SAYS` below, each with its
   reason). Its kappa against the expert is the most a guide-following judge could score on
   this half. That reading of the guide is an AI's and nobody checked it.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from evalbench.io import read_jsonl
from evalbench.judge import agreement_block, construction_block
from evalbench.labels import resolve
from evalbench.schema import SupportLabelRecord

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "datasets" / "patent-chem-v1"
FACTS = ROOT / "docs" / "evalbench" / "label-log-facts.json"
V1_FILE = DATASET / "provisional" / "support_judge_labels.jsonl"
V2_FILE = DATASET / "provisional" / "support_judge_labels_v2.jsonl"

# docs/evalbench/LABEL-LOG.md, "Recheck 1: what came back": "Those three labels are known to
# be wrong: the fault is in the item by construction."
KNOWN_WRONG = ("con-E025", "con-E027", "con-E030")

# Version 1's eleven disagreements with the expert on the DEVELOPMENT half, read one by one.
#   a = the judge is wrong by the guide          b = the expert label is doubtful or wrong
#   c = the code step (is the quote in the passage) decided it
#   d = the guide leaves it open
READING = {
    "con-E001": (
        "a",
        "clean by construction; the judge faulted the statement for leaving out "
        "what the quote says about the method",
    ),
    "con-E006": (
        "a",
        "clean by construction; the judge faulted the statement for leaving out "
        "the tube furnace that the quote mentions",
    ),
    "sys-589f1a2fcd1f": (
        "a",
        "the judge wanted the process named inside the quote; owner "
        "ruling C lets the passage supply the subject of a bare value",
    ),
    "sys-a7cbfdd36680": ("a", "the same: a bare range, its subject in the sentence around it"),
    "con-E023": (
        "a",
        "both reject (minus signs dropped); the judge said unsupported, the "
        "guide's worked call C gives partial for a wrong number. The guide never "
        "says so in words, so this is also d",
    ),
    "con-E024": (
        "a",
        "the same: 12 h against 10 h, unsupported where worked call C gives partial; also d",
    ),
    "con-E025": ("b", "known wrong label: K for °C is a planted fault, the expert accepted it"),
    "con-E030": ("b", "known wrong label: nm for μm is a planted fault, the expert accepted it"),
    "sys-01f0e7651876": (
        "b",
        "the statement adds a radiographic examination and its result; "
        "the quote carries only the tensile test. Owner ruling D makes that "
        "partial, which is what the judge said; the expert said supported",
    ),
    "sys-0ac5b1c26efc": (
        "c",
        "the quote is two pieces of a claim joined with the middle cut "
        "out, so the code does not find it. The expert wrote the reason "
        "quote_not_in_passage and the label partial, a pair the guide rules "
        "out. The guide has no rule for a shortened quote: also d",
    ),
    "sys-256602db1132": ("c", "the same claim, the same kind of shortened quote; also d"),
}

# What the guide or the construction says for the five development items where that differs
# from the expert label. Used for side figure 2 only.
GUIDE_SAYS = {
    "con-E025": "partial",  # a changed unit is a wrong number (guide table; worked call C)
    "con-E030": "partial",  # the same
    "sys-01f0e7651876": "partial",  # an extra condition the quote lacks (owner ruling D)
    "sys-0ac5b1c26efc": "invalid_citation",  # question 1, by the letter: the quote is not there
    "sys-256602db1132": "invalid_citation",  # the same
}


def _half_ids(half: str) -> list[str]:
    """The labelled item ids of one half, in the order of `support_items.jsonl`.

    WHY that order: the interval of kappa is a bootstrap with a fixed seed, and a bootstrap
    draws by position. With the items in the same order as `evalbench run` uses, this script
    prints the same interval as the run does. Only the id of each item is read here.
    """
    split = json.loads((DATASET / "sampling" / "judge_split_2.json").read_text(encoding="utf-8"))
    wanted = set(split["development" if half == "development" else "held_out"]["item_ids"])
    with (DATASET / "support_items.jsonl").open(encoding="utf-8") as f:
        in_file_order = [json.loads(line)["item_id"] for line in f if line.strip()]
    return [i for i in in_file_order if i in wanted]


def _labels(path: Path, keep: set[str]) -> dict[str, str]:
    """item id -> label, for the kept ids only. Records of other items are dropped at once."""
    return {
        r.item_id: r.label.value for r in read_jsonl(path, SupportLabelRecord) if r.item_id in keep
    }


def _expert(keep: set[str]) -> dict[str, str]:
    records = [
        r
        for r in read_jsonl(DATASET / "labels" / "support.jsonl", SupportLabelRecord)
        if r.item_id in keep
    ]
    return {key[1]: r.deciding.label.value for key, r in resolve(records).items() if r.deciding}


def _line(name: str, block: dict) -> str:
    if not block["n"] or block["kappa"] is None:
        return f"  {name}: n={block['n']}, kappa undefined"
    low, high = block["kappa_interval"]
    a_low, a_high = block["raw_agreement_interval"]
    same = round(block["raw_agreement"] * block["n"])
    return (
        f"  {name}: n={block['n']}  kappa {block['kappa']:.3f} ({low:.3f} to {high:.3f})  "
        f"same label {same} of {block['n']}, {block['raw_agreement']:.3f} "
        f"({a_low:.3f} to {a_high:.3f})  no answer {block['no_answer']}"
    )


def report(half: str, judge_name: str, judge: dict[str, str], ids: list[str], facts: dict) -> None:
    keep = set(ids)
    expert = _expert(keep)
    led = set(facts["ai_led_items"])
    print(f"\n{judge_name} on the {half} half ({len(judge)} of {len(ids)} items judged)")
    everyone = agreement_block(ids, expert, judge)
    print(_line("all expert labels     ", everyone))
    print(
        _line(
            "not AI-led            ",
            agreement_block([i for i in ids if i not in led], expert, judge),
        )
    )
    print("  rows: expert label; columns: judge label")
    for gold, row in everyone["confusion_matrix"].items():
        print(f"    {gold:17s} " + "  ".join(f"{said} {n}" for said, n in row.items()))
    print(f"  disagreements: {', '.join(everyone['disagreements']) or 'none'}")
    left = [i for i in ids if i not in KNOWN_WRONG]
    print("  SIDE FIGURE, not the rule: without the labels known to be wrong")
    print(_line(f"all, {len(ids) - len(left)} left out     ", agreement_block(left, expert, judge)))
    print(
        _line(
            "not AI-led, same      ",
            agreement_block([i for i in left if i not in led], expert, judge),
        )
    )
    c = construction_block(
        [i for i in facts["clean_items"] if i in keep],
        [i for i in facts["planted_fault_items"] if i in keep],
        judge,
    )
    print(
        f"  by construction: clean accepted {c['clean_passed']} of {c['clean_n']} "
        f"(refused: {', '.join(c['clean_refused']) or 'none'}); planted faults rejected "
        f"{c['planted_rejected']} of {c['planted_n']} "
        f"(let through: {', '.join(c['planted_let_through']) or 'none'})"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("half", choices=["development", "held-out"])
    parser.add_argument("--v2", type=Path, default=V2_FILE, help="version 2 label file")
    args = parser.parse_args(argv)
    ids = _half_ids(args.half)
    keep = set(ids)
    facts = json.loads(FACTS.read_text(encoding="utf-8"))
    report(args.half, "VERSION 1", _labels(V1_FILE, keep), ids, facts)
    if args.v2.is_file():
        report(args.half, f"VERSION 2 ({args.v2.name})", _labels(args.v2, keep), ids, facts)
    else:
        print(f"\nVERSION 2: no label file at {args.v2}")
    if args.half == "development":
        expert = _expert(keep)
        v1 = _labels(V1_FILE, keep)
        print("\nVersion 1's disagreements on the development half, read one by one")
        tally: dict[str, int] = {}
        for item_id in sorted(i for i in ids if v1.get(i) != expert[i]):
            kind, why = READING[item_id]
            tally[kind] = tally.get(kind, 0) + 1
            print(f"  ({kind}) {item_id}: expert {expert[item_id]}, judge {v1[item_id]}. {why}")
        print("  count by kind: " + ", ".join(f"({k}) {n}" for k, n in sorted(tally.items())))
        follows_guide = {**expert, **GUIDE_SAYS}
        print("\nSIDE FIGURE, not the rule: a judge that follows the guide, development half")
        print(_line("against the expert    ", agreement_block(ids, expert, follows_guide)))
        led = set(facts["ai_led_items"])
        print(
            _line(
                "not AI-led            ",
                agreement_block([i for i in ids if i not in led], expert, follows_guide),
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
