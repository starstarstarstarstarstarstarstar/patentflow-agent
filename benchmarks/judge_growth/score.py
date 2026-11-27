"""Score the one judge version 2 run on judge growth set 1 (RULE.md). No model needed.

    .venv/bin/python benchmarks/judge_growth/score.py          # print, and write results/scores.json
    .venv/bin/python benchmarks/judge_growth/score.py --check  # compare with results/scores.json

Every figure says what it was measured against. None of them is `expert`, and none is added to
the 37-item expert figure of docs/evalbench/JUDGE.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from evalbench.io import read_jsonl
from evalbench.judge import agreement_block, construction_block
from evalbench.metrics import wilson_interval
from evalbench.schema import SupportLabelRecord

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LABELS = HERE / "results" / "judge_v2_labels.jsonl"
SCORES = HERE / "results" / "scores.json"
MARK = 0.70
# The 37-item figures, copied from docs/evalbench/JUDGE.md Part 2, only to print beside these.
BESIDE = {
    "held_out_37_expert_kappa": 0.898,
    "held_out_37_expert_kappa_interval": [0.740, 1.000],
    "held_out_constructed_planted_rejected": "10 of 11",
    "held_out_constructed_clean_accepted": "9 of 9",
}


def _rate(k: int, n: int) -> dict:
    interval = wilson_interval(k, n)
    return {"k": k, "n": n, "interval": [round(x, 3) for x in interval] if interval else None}


def scores() -> dict:
    records = read_jsonl(LABELS, SupportLabelRecord)
    judge = {r.item_id: r.label.value for r in records}
    by_code = {r.item_id for r in records if r.note.startswith("address check:")}
    construction = [
        json.loads(line) for line in (HERE / "construction.jsonl").open(encoding="utf-8")
    ]
    truth = {c["item_id"]: c["truth"] for c in construction}
    a_ids = sorted(truth)
    four = agreement_block(a_ids, truth, judge)
    clean = [c["item_id"] for c in construction if c["role"] == "clean"]
    faults = [c["item_id"] for c in construction if c["role"] == "fault"]
    two = construction_block(clean, faults, judge)
    by_kind = {}
    for kind in sorted({c["fault_kind"] for c in construction if c["fault_kind"]}):
        ids = [c["item_id"] for c in construction if c["fault_kind"] == kind]
        rejected = sum(1 for i in ids if judge.get(i, "supported") != "supported")
        exact = sum(1 for i in ids if judge.get(i) == truth[i])
        by_kind[kind] = {
            "rejected": _rate(rejected, len(ids)),
            "truth_label_given": _rate(exact, len(ids)),
            "judge_labels": dict(Counter(judge.get(i, "no answer") for i in ids)),
        }
    group_a = {
        "measured_against": "by construction (four-label truth read off the guide's worked calls)",
        "items": len(a_ids),
        "decided_by_address_check": len(set(a_ids) & by_code),
        "kappa": four["kappa"],
        "kappa_interval": four["kappa_interval"],
        "raw_agreement": four["raw_agreement"],
        "confusion_matrix_truth_by_judge": four["confusion_matrix"],
        "reaches_mark": four["kappa"] is not None and four["kappa"] >= MARK,
        "planted_rejected": _rate(two["planted_rejected"], two["planted_n"]),
        "planted_let_through": two["planted_let_through"],
        "clean_accepted": _rate(two["clean_passed"], two["clean_n"]),
        "clean_refused": two["clean_refused"],
        "by_kind": by_kind,
    }

    used = json.loads((HERE / "real_faults_used.json").read_text(encoding="utf-8"))
    rows = {}
    for group, name in (("B", "script"), ("C", "ai_reading")):
        for line in (ROOT / "datasets" / "real-faults-v0" / f"{name}.jsonl").open(encoding="utf-8"):
            row = json.loads(line)
            if row["item_id"] in set(used["groups"][group]["kept"]):
                rows[row["item_id"]] = {**row, "group": group}

    def rejected(ids: list[str]) -> dict:
        return _rate(sum(1 for i in ids if judge.get(i, "supported") != "supported"), len(ids))

    b = [i for i, r in rows.items() if r["group"] == "B"]
    b_punct = [i for i in b if rows[i].get("punctuation_only")]
    b_other = [i for i in b if not rows[i].get("punctuation_only")]
    group_b = {
        "measured_against": "counted by script (every row is a fault: quote not in the cited passage)",
        "items": len(b),
        "rejected": rejected(b),
        "rejected_not_punctuation_only": rejected(b_other),
        "rejected_punctuation_only": rejected(b_punct),
        "decided_by_address_check": len(set(b) & by_code),
        "judge_labels": dict(Counter(judge.get(i, "no answer") for i in b)),
        "judge_labels_punctuation_only": dict(Counter(judge.get(i, "no answer") for i in b_punct)),
    }
    c = [i for i, r in rows.items() if r["group"] == "C"]
    c_fault = [i for i in c if rows[i]["truth"] == "fault"]
    c_ok = [i for i in c if rows[i]["truth"] == "correct"]
    group_c = {
        "measured_against": "AI reading (Claude, blind); weakest group, never a headline",
        "items": len(c),
        "faults_rejected": rejected(c_fault),
        "correct_accepted": _rate(sum(1 for i in c_ok if judge.get(i) == "supported"), len(c_ok)),
        "decided_by_address_check": len(set(c) & by_code),
    }
    missing = sorted((set(a_ids) | set(rows)) - set(judge))
    return {
        "schema": "judge-growth-scores/1",
        "judge": records[0].labeler_id if records else None,
        "records": len(records),
        "missing": missing,
        "mark": MARK,
        "group_A": group_a,
        "group_B": group_b,
        "group_C": group_c,
        "beside_not_merged": BESIDE,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    text = json.dumps(scores(), indent=2) + "\n"
    if args.check:
        same = SCORES.read_text(encoding="utf-8") == text
        print("same" if same else "DIFFER")
        return 0 if same else 1
    SCORES.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
