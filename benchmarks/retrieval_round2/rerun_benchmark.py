"""Round 2: rerun the 16-question benchmark on the 11-week index.

    .venv/bin/python benchmarks/retrieval_round2/rerun_benchmark.py          # all questions without a result yet
    .venv/bin/python benchmarks/retrieval_round2/rerun_benchmark.py --only Q08

Why a wrapper and not `benchmarks/run_benchmark.py` itself: that script writes into
`benchmarks/results/` and rebuilds `benchmarks/RESULTS.md`, and both hold the BEFORE run, which
must stay as it was. This file reuses its two functions (`run_query`, `measure`) unchanged, so a
question is run and measured exactly the same way, and only the output folder differs.

Settings are the BEFORE run's (`run_benchmark.ENV`) plus three that did not exist or had other
defaults then:
- the index is the round 2 file (11 weekly files instead of 1);
- the ProofLayer engine is switched OFF for retrieval and for model calls, because the BEFORE
  runs (2026-11-18 to 20) were made before the engine existed (build step 15).
The code has changed in other places since then, so "same settings" is not "same program".
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE / "results"
ROUND2 = {
    "PATENTFLOW_BULK_INDEX_PATH": str(ROOT / "var/bulk_index_r2.sqlite3"),
    "PATENTFLOW_ENGINE_RETRIEVAL": "off",
    "PATENTFLOW_ENGINE_LLM": "off",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--timeout", type=int, default=1800)
    a = ap.parse_args()
    # Set before importing anything from patentflow: settings are read once and cached, and
    # `measure` reads the run back through the same settings (same run database).
    os.environ.update(ROUND2)
    sys.path.insert(0, str(ROOT / "benchmarks"))
    import run_benchmark as rb

    rb.ENV = {**rb.ENV, **ROUND2}  # run_query passes rb.ENV to each `patentflow run` process
    OUT.mkdir(parents=True, exist_ok=True)
    for q in json.loads((ROOT / "benchmarks/queries.json").read_text()):
        out = OUT / f"{q['id']}.json"
        if (a.only and q["id"] not in a.only) or (not a.only and out.exists()):
            continue
        print(f"[{time.strftime('%H:%M:%S')}] {q['id']} {q['question']}", flush=True)
        res = rb.measure(q, rb.run_query(q, a.timeout))
        res["settings"] = rb.ENV
        out.write_text(json.dumps(res, indent=1, default=str))
        print(
            f"  -> {res['status']} {res['wall_s']}s facts={res.get('facts')} "
            f"verif={res.get('verification')} on_class={res.get('documents_on_class')}/{res.get('documents')}",
            flush=True,
        )
    print("RERUN_DONE", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
