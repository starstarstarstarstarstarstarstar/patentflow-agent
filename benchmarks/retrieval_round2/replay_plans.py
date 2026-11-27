"""Replay each BEFORE run's saved search plan on the old and the new index. No model is called.

    .venv/bin/python benchmarks/retrieval_round2/replay_plans.py

Why: in a live rerun the model writes a new search plan, so a change in on-topic documents mixes two
causes, a bigger corpus and a different plan. Here the plan is held fixed (the one stored with each
BEFORE run) and only the index changes. The documents are chosen by the pipeline's own
`stage_retrieve` (engine off, as in the BEFORE runs), and counted on-topic by the BEFORE runner's
own CPC-prefix rule. Writes `replay.json`. Opens the indexes to search only.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
INDEXES = {
    "old_1_week": ROOT / "var/bulk_index.sqlite3",
    "new_11_weeks": ROOT / "var/bulk_index_r2.sqlite3",
}


def on_class(q: dict, docs) -> int:
    """The BEFORE runner's rule (`run_benchmark.measure`), copied to keep this script read-only."""
    expected = tuple(c.replace(" ", "") for c in q["cpc"])
    return sum(1 for d in docs if any(c.replace(" ", "").startswith(expected) for c in d.cpc))


def main() -> int:
    os.environ.update(
        PATENTFLOW_PROVIDER="uspto_bulk_xml",
        PATENTFLOW_MAX_DOCUMENTS="10",
        PATENTFLOW_PASSAGES_PER_DOCUMENT="15",
        PATENTFLOW_ENGINE_RETRIEVAL="off",
        PATENTFLOW_ENGINE_LLM="off",
    )
    sys.path.insert(0, str(ROOT / "src"))
    from patentflow.config import Settings
    from patentflow.pipeline.orchestrator import ResearchOrchestrator
    from patentflow.providers import get_provider
    from patentflow.service import PatentFlowService

    store = PatentFlowService(Settings()).store
    queries = {q["id"]: q for q in json.loads((ROOT / "benchmarks/queries.json").read_text())}
    rows = []
    orchs = {}
    for name, path in INDEXES.items():
        s = Settings(bulk_index_path=path)
        orchs[name] = ResearchOrchestrator(
            s, get_provider(s, "uspto_bulk_xml"), llm=None, store=None
        )
    for path in sorted((ROOT / "benchmarks/results").glob("Q*.json")):
        r = json.loads(path.read_text())
        q = queries[r["id"]]
        saved = store.get(r["run_id"])
        row = {
            "id": r["id"],
            "saved_run_on_class": on_class(q, saved.documents),
            "saved_run_docs": len(saved.documents),
        }
        for name, orch in orchs.items():
            run = saved.model_copy(deep=True)
            run.documents = []
            orch.stage_retrieve(run)  # the plan stored with the BEFORE run, unchanged
            row[name] = {
                "docs": len(run.documents),
                "on_class": on_class(q, run.documents),
                "documents": [d.publication_number for d in run.documents],
            }
        rows.append(row)
        print(
            r["id"],
            row["saved_run_on_class"],
            row["old_1_week"]["on_class"],
            row["new_11_weeks"]["on_class"],
            flush=True,
        )
    (HERE / "replay.json").write_text(json.dumps(rows, indent=1) + "\n")
    for k in ("saved_run_on_class",):
        print(k, sum(r[k] for r in rows))
    for name in INDEXES:
        print(
            name, sum(r[name]["on_class"] for r in rows), "of", sum(r[name]["docs"] for r in rows)
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
