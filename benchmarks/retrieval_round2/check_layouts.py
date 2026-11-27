"""Do the full and the compact index return the same results on the same week?

Run while the round 2 index holds ONLY `ipa241226`. Uses the search terms saved with each of the
16 benchmark runs, so no model is needed. Writes layout_check.json. Opens both indexes to search
only.
"""

from __future__ import annotations

import json
from pathlib import Path

from patentflow.cli import _service
from patentflow.retrieval.index import CorpusIndex
from patentflow.schemas import SearchQuery

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def main() -> int:
    old = CorpusIndex(ROOT / "var/bulk_index.sqlite3")
    new = CorpusIndex(ROOT / "var/bulk_index_r2.sqlite3")
    assert not old.compact and new.compact
    assert old.count() == new.count() == 8116, (old.count(), new.count())
    store, rows = _service().store, []
    for path in sorted((ROOT / "benchmarks/results").glob("Q*.json")):
        result = json.loads(path.read_text())
        run = store.get(result["run_id"])
        query = SearchQuery(any_terms=run.plan.search_terms, limit=40)  # as the pipeline asks
        a = [(d.publication_number, d.relevance) for d in old.search(query)]
        b = [(d.publication_number, d.relevance) for d in new.search(query)]
        saved = {d.publication_number for d in run.documents}
        rows.append(
            {
                "id": result["id"],
                "results": len(a),
                "same_documents_order_and_scores": a == b,
                "saved_run_documents": len(saved),
                "saved_run_documents_found_again": len(saved & {p for p, _ in b}),
            }
        )
        print(rows[-1])
    (HERE / "layout_check.json").write_text(json.dumps(rows, indent=1) + "\n")
    same = sum(r["same_documents_order_and_scores"] for r in rows)
    print(f"identical: {same} of {len(rows)} questions, {sum(r['results'] for r in rows)} results")
    return 0 if same == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
