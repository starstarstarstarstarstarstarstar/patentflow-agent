"""Draw the fresh audit sample of verifier version 6, by the rule in FRESH-SAMPLE-RULE.md.

    .venv/bin/python benchmarks/verifier_v6/draw_fresh.py          # write the ids, print counts
    .venv/bin/python benchmarks/verifier_v6/draw_fresh.py --check  # redraw, compare with the file

It prints counts only. It never prints a statement: the sample must not be read before the
single scoring (method rule M1). It needs the local run store (`var/`), which holds the facts
and passages of every saved run.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))

SEED = "patentflow-verifier-v6-fresh"
SIZE = 40
POOL_FILES = (
    [f"benchmarks/results/Q{i:02d}.json" for i in range(1, 17)]
    + sorted(
        str(p.relative_to(ROOT)) for p in (ROOT / "benchmarks/prosecution/results").glob("*.json")
    )
    + sorted(
        str(p.relative_to(ROOT))
        for p in (ROOT / "benchmarks/prosecution/unseen/results").glob("*.json")
    )
    + [f"benchmarks/retrieval_round2/results/Q{i:02d}.json" for i in range(1, 11)]
)


def runs():
    """Yield (result file, stored run) for every file of the pool."""
    from patentflow.cli import _service

    store = _service().store
    for rel in POOL_FILES:
        r = json.loads((ROOT / rel).read_text())
        yield rel, store.get(r["run_id"])


def held_back(checker, run) -> list[str]:
    """Fact ids the checker does not call supported, in one run."""
    from patentflow.pipeline.verification import (
        PROSECUTION_LABEL_WORDS_V5 as PROSECUTION_LABEL_WORDS,
    )

    docs = {d.publication_number: d for d in run.documents}
    labels = PROSECUTION_LABEL_WORDS if run.kind == "prosecution" else frozenset()
    out = []
    for f in run.facts:
        if checker.check_fact(f, docs, extra_label_words=labels).status.value != "supported":
            out.append(f.fact_id)
    return out


def draw() -> list[dict]:
    from checker_versions import frozen

    v5 = frozen(5)
    tuning = json.loads((HERE / "tuning_set.json").read_text())
    tuning_ids = {t["fact_id"] for t in tuning}
    tuning_docs = {t["document"] for t in tuning}
    pool, excluded = [], {"tuning fact": 0, "tuning document": 0}
    for rel, run in runs():
        doc_of = {f.fact_id: f.publication_number for f in run.facts}
        for fid in held_back(v5, run):
            if fid in tuning_ids:
                excluded["tuning fact"] += 1
            elif doc_of[fid] in tuning_docs:
                excluded["tuning document"] += 1
            else:
                pool.append({"fact_id": fid, "source": rel, "document": doc_of[fid]})
    pool.sort(key=lambda x: (x["source"], x["fact_id"]))
    sample = random.Random(SEED).sample(pool, min(SIZE, len(pool)))
    print(f"pool {len(pool)}; excluded {excluded}; sample {len(sample)}")
    by_source: dict[str, int] = {}
    for s in sample:
        key = s["source"].rsplit("/", 1)[0]
        by_source[key] = by_source.get(key, 0) + 1
    print("sample by folder:", dict(sorted(by_source.items())))
    return sample


def main() -> None:
    sample = draw()
    target = HERE / "fresh_sample_ids.json"
    if "--check" in sys.argv:
        same = json.loads(target.read_text()) == sample
        print("same as the file" if same else "DIFFERENT from the file")
        sys.exit(0 if same else 1)
    target.write_text(json.dumps(sample, indent=1) + "\n")
    print(f"written {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
