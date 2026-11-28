"""Judge version 2 as a second opinion, tried on the 150 gate-1 items (now a DEVELOPMENT set).

    .venv/bin/python benchmarks/second_opinion/judge_gate1.py judge   # model loaded; blind to labels
    .venv/bin/python benchmarks/second_opinion/judge_gate1.py score   # reads the owner's labels

Gate 1 has been scored (docs/evalbench/GATE-V1-RESULT.md), so these 150 items are seen and may be
used for development. Nothing measured here is a gate result: a second opinion must be scored on
a new sample under GATE-V2.

`judge` reads only the items and the guide, never `labels/`, and writes AI records to a work file
under `var/`. `score` asks: of the facts checker version 7 releases, how many of the owner's wrong
ones does the judge stop, and how many of the correct ones does it stop too?
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from evalbench.io import append_jsonl, read_jsonl  # noqa: E402
from evalbench.schema import SupportItem, SupportLabelRecord  # noqa: E402

DATASET = ROOT / "datasets" / "patent-gate-v1"
WORK = ROOT / "var" / "evalbench" / "second_opinion" / "gate1_judge_v2.jsonl"
OUT = ROOT / "benchmarks" / "second_opinion" / "gate1_dev.json"


def judge() -> None:
    from evalbench.judge_v2 import FROZEN_MODEL, run_judge_v2
    from evalbench.llm import OpenAICompatibleClient

    items = list(read_jsonl(DATASET / "support_items.jsonl", SupportItem))
    guide = (DATASET / "GUIDE.md").read_text(encoding="utf-8")
    WORK.parent.mkdir(parents=True, exist_ok=True)
    done = [r.item_id for r in read_jsonl(WORK, SupportLabelRecord)] if WORK.is_file() else []
    client = OpenAICompatibleClient(model=FROZEN_MODEL)
    print(f"items {len(items)}, done {len(done)}, model {client.model}", flush=True)
    n = run_judge_v2(
        items,
        guide,
        client,
        guide_version="1.1",
        done=done,
        on_record=lambda r: append_jsonl(WORK, r),
        on_failure=lambda i, why: print(f"FAILED {i}: {why[:120]}", flush=True),
        workers=1,  # two at once overlapped with a stray run and drew 400s
    )
    print(f"judged {n}")


def score() -> None:
    from evalbench.gate import default_checkers, load_and_check

    checked = load_and_check(DATASET)
    v7 = default_checkers()["v7"]
    ai = {r.item_id: str(r.label.value) for r in read_jsonl(WORK, SupportLabelRecord)}
    rows = []
    for i, item in checked["items"].items():
        rows.append(
            {
                "item_id": i,
                "stratum": checked["strata"][i],
                "owner": checked["labels"][i],
                "v7_releases": v7(item),
                "judge": ai.get(i),
            }
        )
    rel = [r for r in rows if r["v7_releases"]]

    def count(cond):
        return sum(1 for r in rel if cond(r))

    out = {
        "judged": sum(r["judge"] is not None for r in rows),
        "v7_released": len(rel),
        "v7_released_wrong": count(lambda r: r["owner"] != "supported"),
        "wrong_stopped_by_judge": count(
            lambda r: r["owner"] != "supported" and r["judge"] != "supported"
        ),
        "correct_stopped_by_judge": count(
            lambda r: r["owner"] == "supported" and r["judge"] != "supported"
        ),
        "both_release_wrong": count(
            lambda r: r["owner"] != "supported" and r["judge"] == "supported"
        ),
        "both_release": count(lambda r: r["judge"] == "supported"),
        "rows": rows,
    }
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    print({k: v for k, v in out.items() if k != "rows"})


if __name__ == "__main__":
    {"judge": judge, "score": score}[sys.argv[1]]()
