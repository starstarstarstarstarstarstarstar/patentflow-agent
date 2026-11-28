"""Version 6 against the working rules.py on the 200 AI-labelled TUNING facts. AI labels: not accuracy.

    .venv/bin/python benchmarks/verifier_v7/tuning_eval.py [--list]

"AI wrong" = either AI pass labelled the fact other than supported (the two passes agree on 138 of 150
facts labelled twice). Prints released counts by AI reading, and with --list every fact whose verdict moved.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "benchmarks" / "evalbench")]

from checker_versions import around_rules, frozen, judge  # noqa: E402

from evalbench.schema import SupportItem  # noqa: E402
from prooflayer.verify import rules  # noqa: E402


def load(name: str) -> dict[str, dict]:
    path = HERE / "provisional" / name
    return {
        json.loads(x)["item_id"]: json.loads(x) for x in path.read_text().splitlines() if x.strip()
    }


def main() -> None:
    v6, v7 = frozen(6), around_rules(rules)
    a, b = load("ai_labels.jsonl"), load("ai_labels_repeat.jsonl")
    items = {
        json.loads(x)["item_id"]: json.loads(x)
        for x in (HERE / "tuning_items.jsonl").read_text().splitlines()
    }
    c = Counter()
    moved = []
    for k, lab in a.items():
        it = SupportItem.model_validate(items[k])
        good = lab["label"] == "supported" and (k not in b or b[k]["label"] == "supported")
        s6 = judge(v6, it).status.value
        s7 = judge(v7, it).status.value
        c[("v6", s6 == "supported", good)] += 1
        c[("v7", s7 == "supported", good)] += 1
        if s6 != s7:
            moved.append((k, s6, s7, "AI ok" if good else "AI WRONG", lab["note"][:150]))
    for v in ("v6", "v7"):
        rel_ok, rel_bad = c[(v, True, True)], c[(v, True, False)]
        held_ok = c[(v, False, True)]
        print(
            f"{v}: released {rel_ok + rel_bad} (AI wrong {rel_bad}); AI-correct held back {held_ok}"
        )
    print(f"moved {len(moved)}")
    # Weighted as GATE-V1.md section 5 weighs the test sample: stratum B (v6 holds back) is labelled
    # whole, stratum A (v6 releases) is a sample, so each is weighted by its size in the tuning pool.
    strata = {"A": [], "B": []}
    for it in items.values():
        strata[
            "A" if judge(v6, SupportItem.model_validate(it)).status.value == "supported" else "B"
        ].append(it)
    for name, checker in (("v6", v6), ("v7", v7)):
        num = den = 0.0
        for s, pool in strata.items():
            m = sum(
                judge(checker, SupportItem.model_validate(it)).status.value == "supported"
                for it in pool
            )
            lab = [
                k
                for k in a
                if items[k] in pool
                and judge(checker, SupportItem.model_validate(items[k])).status.value == "supported"
            ]
            bad = sum(
                not (a[k]["label"] == "supported" and (k not in b or b[k]["label"] == "supported"))
                for k in lab
            )
            r = bad / len(lab) if lab else 0.0
            num, den = num + m * r, den + m
            print(
                f"  {name} stratum {s}: pool releases {m}; labelled released {len(lab)}, AI wrong {bad}"
            )
        print(
            f"{name}: weighted AI wrong-pass estimate {num / den:.1%} (AI labels: tuning help, not accuracy)"
        )
    if "--list" in sys.argv:
        for m in moved:
            print(*m, sep=" | ")


if __name__ == "__main__":
    main()
