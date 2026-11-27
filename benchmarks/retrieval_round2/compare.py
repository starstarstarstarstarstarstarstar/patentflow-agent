"""Before and after, per question: on-topic documents, CMP and ceramics, and the quote rates.

    .venv/bin/python benchmarks/retrieval_round2/compare.py

Reads the BEFORE result files (`benchmarks/results/`) and the AFTER ones (`results/` beside this
file), and the runs they name in the run database. Calls no model and writes no result file:
only `compare.json` beside this script.

Three quote measures, because "quote-verification rate" can mean either of two things:
- `quote_found`: the BEFORE runner's own check (quote occurs in the cited passage after its
  normaliser). This is where the published 2360/2576 (91.6%) comes from. Not the checker.
- `checker_stored`: the checker verdicts stored in the result file (BEFORE: version 3, as
  re-scored by `benchmarks/rescore.py`; AFTER: the version the run itself used).
- `checker_v5`: every stored fact checked again now with the current checker, so both sides are
  scored by the same rules.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))


def recheck(store, run_id: str) -> Counter:
    from patentflow.pipeline.verification import check_fact

    run = store.get(run_id)
    docs = {d.publication_number: d for d in run.documents}
    return Counter(check_fact(f, docs).status.value for f in run.facts)


def side(store, path: Path) -> dict:
    r = json.loads(path.read_text())
    v5 = recheck(store, r["run_id"]) if r.get("run_id") else Counter()
    return {
        "status": r["status"],
        "on_class": r.get("documents_on_class", 0),
        "docs": r.get("documents", 0),
        "facts": r.get("facts", 0),
        "quote_found": r.get("quote_in_cited_passage", 0),
        "checker_stored_version": r.get("verifier_version"),
        "checker_stored_supported": r.get("verification", {}).get("supported", 0),
        "checker_v5_supported": v5.get("supported", 0),
        "checker_v5": dict(v5),
        "wall_s": r.get("wall_s"),
    }


def main() -> int:
    from patentflow.cli import _service
    from patentflow.pipeline.verification import VERIFIER_VERSION

    assert VERIFIER_VERSION == 5, VERIFIER_VERSION  # the column is named for it
    store = _service().store
    replay = {r["id"]: r for r in json.loads((HERE / "replay.json").read_text())}
    rows = []
    for before in sorted((ROOT / "benchmarks/results").glob("Q*.json")):
        after = HERE / "results" / before.name
        q = json.loads(before.read_text())
        row = {
            "id": q["id"],
            "tech": q["tech"],
            "before": side(store, before),
            "after": side(store, after) if after.exists() else None,
            "replay_new_index_on_class": replay[q["id"]]["new_11_weeks"]["on_class"],
        }
        rows.append(row)
    (HERE / "compare.json").write_text(json.dumps(rows, indent=1) + "\n")

    def pct(a, b):
        return f"{100 * a / b:.1f}%" if b else "n/a"

    print(
        "| ID | Area | on-topic before | after (live) | after (old plan, replay) | quote found before | after "
        "| checker v3 before | v5 before | v5 after |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|")
    tot = Counter()
    for r in rows:
        b, a = r["before"], r["after"] or {}
        print(
            f"| {r['id']} | {r['tech']} | {b['on_class']}/{b['docs']} | {a.get('on_class', '-')}/{a.get('docs', '-')} "
            f"| {r['replay_new_index_on_class']}/10 "
            f"| {b['quote_found']}/{b['facts']} | {a.get('quote_found', '-')}/{a.get('facts', '-')} "
            f"| {b['checker_stored_supported']}/{b['facts']} | {b['checker_v5_supported']}/{b['facts']} "
            f"| {a.get('checker_v5_supported', '-')}/{a.get('facts', '-')} |"
        )
        for k in (
            "on_class",
            "docs",
            "facts",
            "quote_found",
            "checker_stored_supported",
            "checker_v5_supported",
        ):
            tot["b_" + k] += b[k]
            tot["a_" + k] += a.get(k, 0)
        tot["replay"] += r["replay_new_index_on_class"]
        tot["done"] += bool(a)
    print()
    print(f"after runs present: {tot['done']} of {len(rows)}")
    print(
        f"on-topic: before {tot['b_on_class']}/{tot['b_docs']}, after {tot['a_on_class']}/{tot['a_docs']}, "
        f"replay {tot['replay']}/160"
    )
    for k, name in (
        ("quote_found", "quote found"),
        ("checker_stored_supported", "checker stored"),
        ("checker_v5_supported", "checker v5"),
    ):
        print(
            f"{name}: before {tot['b_' + k]}/{tot['b_facts']} ({pct(tot['b_' + k], tot['b_facts'])}), "
            f"after {tot['a_' + k]}/{tot['a_facts']} ({pct(tot['a_' + k], tot['a_facts'])})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
