"""AI labels for the version 7 TUNING facts (never the test sample). Not accuracy: tuning help only.

    .venv/bin/python benchmarks/verifier_v7/ai_label.py   # writes provisional/ai_labels.jsonl, resumes

Draw: every tuning fact the frozen version 6 checker holds back, plus tuning facts it releases, sorted by
sha256("patentflow-v7-tuning-ai" + item id), until 200. Each batch of 10 goes to the local `claude` CLI
with the gate guide (datasets/patent-gate-v1/GUIDE.md, version 1.1).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))
OUT = HERE / "provisional" / "ai_labels.jsonl"
SIZE, BATCH = 200, 10
LABELS = {"supported", "partial", "unsupported", "invalid_citation"}
REASONS = {
    "quote_not_in_passage",
    "negation",
    "background_art",
    "wrong_entity",
    "wrong_number",
    "over_generalised",
    "other",
}


def draw() -> list[dict]:
    from checker_versions import frozen, judge

    from evalbench.schema import SupportItem

    v6 = frozen(6)
    items = [json.loads(line) for line in (HERE / "tuning_items.jsonl").read_text().splitlines()]
    held, released = [], []
    for it in items:
        v = judge(v6, SupportItem.model_validate(it)).status.value
        (released if v == "supported" else held).append(it)
    released.sort(
        key=lambda i: hashlib.sha256(
            ("patentflow-v7-tuning-ai" + i["item_id"]).encode()
        ).hexdigest()
    )
    return held + released[: SIZE - len(held)]


PROMPT = """You are labelling patent facts by the guide below. For each item you see a statement, the quote
offered as its evidence and the cited passage. Judge only what is on the screen.

{guide}

Answer with ONLY a JSON array, one object per item, in the order given:
[{{"item_id": "...", "label": "supported|partial|unsupported|invalid_citation",
   "reason": null or one of quote_not_in_passage, negation, background_art, wrong_entity, wrong_number,
   over_generalised, other, "spliced": true if the quote is pieces of the passage joined, else false,
   "note": "one short sentence"}}]

Items:
{items}
"""


def ask(batch: list[dict], guide: str) -> list[dict]:
    shown = [
        {
            "item_id": b["item_id"],
            "statement": b["statement"],
            "quote": b["quote"],
            "passage": b["passage_text"],
        }
        for b in batch
    ]
    prompt = PROMPT.format(guide=guide, items=json.dumps(shown, ensure_ascii=False, indent=1))
    for _ in range(3):
        r = subprocess.run(
            ["claude", "-p", "--model", "sonnet", "--output-format", "text"],
            input=prompt,
            capture_output=True,
            text=True,
            timeout=600,
        )
        text = r.stdout.strip()
        try:
            rows = json.loads(text[text.index("[") : text.rindex("]") + 1])
        except ValueError:
            continue
        ids = [b["item_id"] for b in batch]
        rows = [x for x in rows if x.get("item_id") in ids and x.get("label") in LABELS]
        if sorted(x["item_id"] for x in rows) == sorted(ids):
            for x in rows:
                if x.get("reason") not in REASONS:
                    x["reason"] = None if x["label"] == "supported" else "other"
                x["labeler_kind"] = "ai"
                x["labeler_id"] = "claude-sonnet (claude CLI)"
                x["guide_version"] = "1.1"
            return rows
    raise RuntimeError(f"batch starting {batch[0]['item_id']} failed three times")


def main() -> None:
    sample = draw()
    guide = (ROOT / "datasets/patent-gate-v1/GUIDE.md").read_text()
    done = set()
    if OUT.is_file():
        done = {
            json.loads(line)["item_id"] for line in OUT.read_text().splitlines() if line.strip()
        }
    todo = [s for s in sample if s["item_id"] not in done]
    batches = [todo[i : i + BATCH] for i in range(0, len(todo), BATCH)]
    OUT.parent.mkdir(exist_ok=True)
    print(
        f"sample {len(sample)}; already labelled {len(done)}; batches to run {len(batches)}",
        flush=True,
    )
    with ThreadPoolExecutor(4) as pool:
        for rows in pool.map(lambda b: ask(b, guide), batches):
            with OUT.open("a") as fh:
                for x in rows:
                    fh.write(json.dumps(x, ensure_ascii=False, sort_keys=True) + "\n")
            print(f"+{len(rows)}", flush=True)


if __name__ == "__main__":
    main()
