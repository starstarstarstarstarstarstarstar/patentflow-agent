"""Facts released (`supported`) by checker versions 5, 6 and 7 on the 16 runs of benchmark rerun 2.

    .venv/bin/python benchmarks/verifier_v7/recount.py

Counts only: a released fact is not a correct fact. Versions 5 and 6 come from their frozen copies,
version 7 is the rules on disk. Needs the local run store (`var/`).
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "benchmarks" / "evalbench"))
RESULTS = ROOT / "benchmarks" / "retrieval_round2" / "results_rerun2"


def main() -> None:
    from checker_versions import frozen

    from patentflow.cli import _service
    from patentflow.pipeline.verification import VERIFIER_VERSION, check_fact

    checkers = {
        "v5": frozen(5).check_fact,
        "v6": frozen(6).check_fact,
        f"v{VERIFIER_VERSION}": check_fact,
    }
    store = _service().store
    total = {k: Counter() for k in checkers}
    facts = 0
    print(f"{'question':9} {'facts':>6} " + " ".join(f"{k + ' released':>12}" for k in checkers))
    for i in range(1, 17):
        run = store.get(json.loads((RESULTS / f"Q{i:02d}.json").read_text())["run_id"])
        docs = {d.publication_number: d for d in run.documents}
        row = {k: Counter(c(f, docs).status.value for f in run.facts) for k, c in checkers.items()}
        for k in checkers:
            total[k] += row[k]
        facts += len(run.facts)
        print(
            f"Q{i:02d}       {len(run.facts):6} "
            + " ".join(f"{row[k]['supported']:12}" for k in checkers)
        )
    print(f"{'all':9} {facts:6} " + " ".join(f"{total[k]['supported']:12}" for k in checkers))
    for k in checkers:
        print(f"  {k}: " + ", ".join(f"{s} {n}" for s, n in sorted(total[k].items())))


if __name__ == "__main__":
    main()
