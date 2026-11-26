"""Count what a checker does on each half of `datasets/papers-mini-v0`. Counts only.

    .venv/bin/python benchmarks/papers/score_split.py --checker 4               # frozen version 4
    .venv/bin/python benchmarks/papers/score_split.py --checker live --half dev # the rules on disk
    .venv/bin/python benchmarks/papers/score_split.py --checker live --half dev --show
    .venv/bin/python benchmarks/papers/score_split.py --checker live --half held --once

Every figure is BY CONSTRUCTION: a script planted each fault, nobody judged an item. "Rejected"
means any verdict other than `supported`. None of this is accuracy.

THE TWO HALVES (`sampling/dev_papers_1.json`, written by `split_papers.py`):

- development: a rule may be shaped on these. `--show` lists the items a checker gets wrong.
- held out: scored ONCE, when the rule is finished and committed.

HOW THE SCRIPT KEEPS THE HELD-OUT HALF HONEST. A promise in a document is easy to break by
accident, so the rules are in the code:

1. `--show` works on the development half only. No option prints a held-out item, statement,
   quote or check result.
2. The rules on disk (`--checker live`) are scored on the held-out half only with `--once`,
   only when the rule file has no uncommitted change, and only if the record file
   `benchmarks/papers/results/held_out_v<N>.json` does not exist yet. The run writes that file.
   A second run stops and prints the record instead.
3. A frozen old version (`--checker 4`) may be counted on both halves at any time: nothing is
   being shaped on it any more. That is where the "before" figures come from.

No model, no network, a few seconds.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from evalbench.io import read_jsonl
from evalbench.planted import FAULT_KINDS
from evalbench.schema import SupportItem

ROOT = Path(__file__).resolve().parents[2]
# `checker_versions.py` lives in a folder that is not a package, so the folder goes on the path.
sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))
import checker_versions  # noqa: E402  (after the sys.path line)

from patentflow.pipeline import verification as live_checker  # noqa: E402

DATASET = ROOT / "datasets" / "papers-mini-v0"
RULES = "src/prooflayer/verify/rules.py"
RESULTS = ROOT / "benchmarks" / "papers" / "results"
PASS = "supported"
HALVES = {"dev": "dev_doc_ids", "held": "held_out_doc_ids"}
NAMES = {"dev": "development half", "held": "held-out half"}


def load() -> tuple[dict[str, list[SupportItem]], dict[str, str | None]]:
    """The items of each half, and for each item id its fault kind (None = a clean item)."""
    split = json.loads((DATASET / "sampling" / "dev_papers_1.json").read_text(encoding="utf-8"))
    items = read_jsonl(DATASET / "support_items.jsonl", SupportItem)
    facts = json.loads((DATASET / "construction_facts.json").read_text(encoding="utf-8"))
    kind: dict[str, str | None] = dict.fromkeys(facts["clean_items"])
    kind.update(facts["planted_fault_kinds"])
    halves = {
        half: [i for i in items if i.doc_id in set(split[key])] for half, key in HALVES.items()
    }
    return halves, kind


def count(checker, items: list[SupportItem], kind: dict[str, str | None]) -> dict:
    """Clean items passed, and planted faults rejected kind by kind, for one list of items."""
    clean_total = clean_passed = 0
    by_kind = {k: {"total": 0, "rejected": 0, "verdicts": Counter()} for k in FAULT_KINDS}
    for item in items:
        verdict = checker_versions.judge(checker, item).status.value
        fault = kind[item.item_id]
        if fault is None:
            clean_total += 1
            clean_passed += verdict == PASS
        else:
            by_kind[fault]["total"] += 1
            by_kind[fault]["rejected"] += verdict != PASS
            by_kind[fault]["verdicts"][verdict] += 1
    return {
        "items": len(items),
        "clean_passed": clean_passed,
        "clean_total": clean_total,
        "planted_rejected": sum(b["rejected"] for b in by_kind.values()),
        "planted_total": sum(b["total"] for b in by_kind.values()),
        "by_fault_kind": {
            k: {"rejected": b["rejected"], "total": b["total"], "verdicts": dict(b["verdicts"])}
            for k, b in by_kind.items()
        },
    }


def print_counts(title: str, c: dict) -> None:
    print(title)
    print(f"  clean items passed       {c['clean_passed']} of {c['clean_total']}")
    print(f"  planted faults rejected  {c['planted_rejected']} of {c['planted_total']}")
    for k in FAULT_KINDS:
        b = c["by_fault_kind"][k]
        verdicts = ", ".join(f"{v} {n}" for v, n in sorted(b["verdicts"].items()))
        print(f"    {k:<16} {b['rejected']} of {b['total']}   ({verdicts})")
    print()


def show(checker, items: list[SupportItem], kind: dict[str, str | None]) -> None:
    """Development half only: every item the checker gets wrong, with the checks that failed."""
    print("  items the checker gets wrong (development half; never printed for the other half):")
    for item in items:
        result = checker_versions.judge(checker, item)
        verdict = result.status.value
        fault = kind[item.item_id]
        wrong = verdict != PASS if fault is None else verdict == PASS
        if not wrong:
            continue
        failed = [f"{c.name}: {c.detail}" for c in result.checks if not c.passed]
        print(f"    {item.item_id} [{fault or 'clean'}] -> {verdict}; failed checks: {failed}")
        print(f"      statement: {item.statement}")
        print(f"      quote:     {item.quote}")
    print()


def held_out_once(checker, version: int, items: list[SupportItem], kind) -> int:
    """Score the rules on disk on the held-out half, one time, and write the record."""
    record = RESULTS / f"held_out_v{version}.json"
    if record.is_file():
        print(f"{record.relative_to(ROOT)} exists: the held-out half was already scored.")
        print("It is not scored again. The record says:")
        print(record.read_text(encoding="utf-8"))
        return 1
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", RULES], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    if dirty:
        print(f"{RULES} has an uncommitted change. Commit the rule first, then score it.")
        return 1
    head = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    counts = count(checker, items, kind)
    made = {
        "what": "checker on the held-out papers of papers-mini-v0, scored once, by construction",
        "verifier_version": version,
        "rules_file": RULES,
        "rules_sha256": hashlib.sha256((ROOT / RULES).read_bytes()).hexdigest(),
        "code_commit": head,
        "split": "datasets/papers-mini-v0/sampling/dev_papers_1.json",
        "counts": counts,
        "limits": (
            "Both halves were made by the same planting script. The figure shows that the rule "
            "holds on papers it was not shaped on, not that it catches the mistakes a real "
            "model makes. No label exists; this is not accuracy."
        ),
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(made, indent=2) + "\n", encoding="utf-8")
    print_counts(
        f"Checker version {version} (the rules on disk), held-out half, SCORED ONCE", counts
    )
    print(f"written: {record.relative_to(ROOT)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--checker", default="4", help="a frozen version number, or `live`")
    parser.add_argument("--half", choices=["dev", "held", "both"], default="both")
    parser.add_argument("--show", action="store_true", help="list wrong items (dev half only)")
    parser.add_argument("--once", action="store_true", help="score the live rules on held out")
    args = parser.parse_args()
    halves, kind = load()

    if args.checker == "live":
        checker, version = live_checker, live_checker.VERIFIER_VERSION
        if args.half != "dev":
            if args.half == "held" and args.once and not args.show:
                return held_out_once(checker, version, halves["held"], kind)
            print(
                "The rules on disk are counted on the development half (--half dev), or once on "
                "the held-out half (--half held --once). Nothing else."
            )
            return 1
        label = f"Checker version {version} (the rules on disk)"
    else:
        checker = checker_versions.frozen(int(args.checker))
        label = f"Checker version {checker.VERIFIER_VERSION} (frozen copy)"
    if args.show and args.half != "dev":
        print("--show lists items, and only development items may be read: use --half dev.")
        return 1

    print("papers-mini-v0, by construction (planted faults). No label, not accuracy.\n")
    for half in ("dev", "held") if args.half == "both" else (args.half,):
        print_counts(
            f"{label}, {NAMES[half]} ({len(halves[half])} items)",
            count(checker, halves[half], kind),
        )
        if args.show:
            show(checker, halves[half], kind)
    return 0


if __name__ == "__main__":
    sys.exit(main())
